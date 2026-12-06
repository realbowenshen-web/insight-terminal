"""技术指标计算：纯函数，输入 close/high/low/volume 序列，输出等长序列。

铁律：
- 数据不足的窗口一律返回 None（不补 0、不用 0 填充前导）——图上断开，不骗人；
- 不引入 pandas，避免打包体积和版本坑；用 list 计算，够快（5000 只 × 250 根 < 3s）。
"""
from __future__ import annotations

from typing import Sequence

Num = float | None


def sma(values: Sequence[Num], n: int) -> list[Num]:
    """简单均值。窗口内任一值为 None ⇒ 该点 None（不跳过缺失凑数）。"""
    out: list[Num] = []
    for i in range(len(values)):
        if i + 1 < n:
            out.append(None)
            continue
        win = values[i + 1 - n: i + 1]
        if any(v is None for v in win):
            out.append(None)
        else:
            out.append(sum(win) / n)  # type: ignore[arg-type]
    return out


def ema(values: Sequence[Num], n: int) -> list[Num]:
    out: list[Num] = []
    k = 2 / (n + 1)
    prev: Num = None
    for v in values:
        if v is None:
            out.append(None)
            continue
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def macd(close: Sequence[Num], fast: int = 12, slow: int = 26, signal: int = 9):
    """返回 (DIF, DEA, MACD柱)。柱 = (DIF-DEA)*2，国内惯例。"""
    ef, es = ema(close, fast), ema(close, slow)
    dif: list[Num] = [None if (a is None or b is None) else a - b for a, b in zip(ef, es)]
    dea = ema(dif, signal)
    hist: list[Num] = [None if (a is None or b is None) else (a - b) * 2
                       for a, b in zip(dif, dea)]
    return dif, dea, hist


def rsi(close: Sequence[Num], n: int = 14) -> list[Num]:
    """沪市常用 Wilder 平滑 RSI。"""
    out: list[Num] = [None] * len(close)
    if len(close) < n + 1:
        return out
    gains, losses = 0.0, 0.0
    for i in range(1, n + 1):
        c0, c1 = close[i - 1], close[i]
        if c0 is None or c1 is None:
            return out
        d = c1 - c0
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(close)):
        c0, c1 = close[i - 1], close[i]
        if c0 is None or c1 is None:
            continue
        d = c1 - c0
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def kdj(high: Sequence[Num], low: Sequence[Num], close: Sequence[Num],
        n: int = 9, k_smooth: int = 3, d_smooth: int = 3):
    """KDJ。K/D 初值 50（国内惯例）。"""
    size = len(close)
    k_out: list[Num] = [None] * size
    d_out: list[Num] = [None] * size
    j_out: list[Num] = [None] * size
    k_prev, d_prev = 50.0, 50.0
    for i in range(size):
        if i + 1 < n:
            continue
        hw = high[i + 1 - n: i + 1]
        lw = low[i + 1 - n: i + 1]
        if any(v is None for v in hw) or any(v is None for v in lw) or close[i] is None:
            continue
        hh, ll = max(hw), min(lw)  # type: ignore[type-var]
        rsv = 50.0 if hh == ll else (close[i] - ll) / (hh - ll) * 100
        k_prev = (rsv + (k_smooth - 1) * k_prev) / k_smooth
        d_prev = (k_prev + (d_smooth - 1) * d_prev) / d_smooth
        k_out[i], d_out[i], j_out[i] = k_prev, d_prev, 3 * k_prev - 2 * d_prev
    return k_out, d_out, j_out


def boll(close: Sequence[Num], n: int = 20, k: float = 2.0):
    mid = sma(close, n)
    upper: list[Num] = []
    lower: list[Num] = []
    for i in range(len(close)):
        if mid[i] is None:
            upper.append(None)
            lower.append(None)
            continue
        win = close[i + 1 - n: i + 1]
        m = mid[i]
        var = sum((v - m) ** 2 for v in win) / n  # type: ignore[operator]
        sd = var ** 0.5
        upper.append(m + k * sd)  # type: ignore[operator]
        lower.append(m - k * sd)  # type: ignore[operator]
    return upper, mid, lower


def atr(high: Sequence[Num], low: Sequence[Num], close: Sequence[Num], n: int = 14):
    """真实波幅均值：衡量波动，用于止损位与仓位。"""
    tr: list[Num] = []
    for i in range(len(close)):
        if i == 0:
            tr.append(None if (high[0] is None or low[0] is None) else high[0] - low[0])
            continue
        h, l, pc = high[i], low[i], close[i - 1]
        if None in (h, l, pc):
            tr.append(None)
            continue
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))  # type: ignore[operator]
    return ema(tr, n)


def max_drawdown(equity: Sequence[Num]) -> Num:
    """最大回撤（负数，如 -0.23 表示 -23%）。"""
    peak: Num = None
    mdd: Num = None
    for v in equity:
        if v is None:
            continue
        peak = v if peak is None or v > peak else peak
        if peak and peak != 0:
            dd = v / peak - 1
            mdd = dd if mdd is None or dd < mdd else mdd
    return mdd


def annualized_return(equity: Sequence[Num], trading_days: int) -> Num:
    if not equity or equity[0] in (None, 0) or equity[-1] is None or trading_days <= 0:
        return None
    try:
        total = equity[-1] / equity[0]  # type: ignore[operator]
    except ZeroDivisionError:
        return None
    if total <= 0:
        return None
    return total ** (252 / trading_days) - 1


def sharpe(returns: Sequence[Num], rf: float = 0.0) -> Num:
    """日收益序列的年化夏普（无风险利率默认 0）。"""
    vals = [r for r in returns if r is not None]
    if len(vals) < 20:
        return None
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    sd = var ** 0.5
    if sd == 0:
        return None
    return (mean - rf / 252) / sd * (252 ** 0.5)


def volatility(returns: Sequence[Num]) -> Num:
    vals = [r for r in returns if r is not None]
    if len(vals) < 20:
        return None
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    return (var ** 0.5) * (252 ** 0.5)


def compute_all(close: Sequence[Num], high: Sequence[Num], low: Sequence[Num],
                volume: Sequence[Num]) -> dict:
    """一次算全套指标，供前端图表与选股共用（同源，避免两处口径不一）。"""
    dif, dea, hist = macd(close)
    k, d, j = kdj(high, low, close)
    bu, bm, bl = boll(close)
    return {
        "ma5": sma(close, 5), "ma10": sma(close, 10), "ma20": sma(close, 20),
        "ma60": sma(close, 60), "ma120": sma(close, 120), "ma250": sma(close, 250),
        "dif": dif, "dea": dea, "macd_hist": hist,
        "rsi6": rsi(close, 6), "rsi14": rsi(close, 14),
        "k": k, "d": d, "j": j,
        "boll_upper": bu, "boll_mid": bm, "boll_lower": bl,
        "atr14": atr(high, low, close, 14),
        "vol_ma5": sma(volume, 5), "vol_ma20": sma(volume, 20),
    }


def last_valid(seq: Sequence[Num]) -> Num:
    for v in reversed(seq):
        if v is not None:
            return v
    return None
