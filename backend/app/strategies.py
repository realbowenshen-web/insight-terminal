"""策略库：每个策略 = 纯函数 (bars, i, ctx) -> 目标仓位 0~1。

铁律：
- 只用 i 及之前的数据（无未来函数）；
- 指标为 None 时不开仓（不猜）；
- 策略只表达"想不想持有"，成交与费用由回测引擎负责（职责分离）。
"""
from __future__ import annotations

from typing import Sequence

from . import indicators as ind
from .backtest import Bar


def _arr(bars: Sequence[Bar], upto: int) -> tuple[list, list, list, list]:
    sl = bars[: upto + 1]
    close = [b.close for b in sl]
    high = [b.high for b in sl]
    low = [b.low for b in sl]
    vol = [b.volume if hasattr(b, "volume") else None for b in sl]
    return close, high, low, vol


# ---------------- 1. 双均线趋势 ----------------

def ma_cross(fast: int = 5, slow: int = 20):
    """快线在慢线上方且价格在慢线上方 ⇒ 满仓；否则空仓。趋势跟随。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close = [b.close for b in bars[: i + 1]]
        if len(close) < slow + 1:
            return 0.0
        f = ind.sma(close, fast)
        s = ind.sma(close, slow)
        if f[i] is None or s[i] is None or close[i] is None:
            return 0.0
        return 1.0 if (f[i] > s[i] and close[i] > s[i]) else 0.0
    return fn


# ---------------- 2. MACD 金叉 ----------------

def macd_cross():
    """DIF 上穿 DEA 且 DIF > 0（多头区）⇒ 满仓；反之下穿或 DIF<0 ⇒ 空仓。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close = [b.close for b in bars[: i + 1]]
        if len(close) < 35:
            return 0.0
        dif, dea, _ = ind.macd(close)
        if None in (dif[i], dea[i], dif[i - 1], dea[i - 1]):
            return 0.0
        golden = dif[i] > dea[i] and dif[i - 1] <= dea[i - 1]
        if golden and dif[i] > 0:
            return 1.0
        if dif[i] < dea[i]:
            return 0.0
        return ctx.get("_hold", 0.0) if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 3. RSI 超卖反弹 ----------------

def rsi_reversal(low_th: float = 30, exit_th: float = 65):
    """RSI 从超卖区上穿 30 ⇒ 买；上到 65 以上 ⇒ 卖。均值回归。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close = [b.close for b in bars[: i + 1]]
        if len(close) < 20:
            return 0.0
        r = ind.rsi(close, 14)
        if r[i] is None or r[i - 1] is None:
            return 0.0
        if r[i - 1] <= low_th < r[i]:
            return 1.0
        if r[i] >= exit_th:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 4. KDJ 金叉 ----------------

def kdj_golden():
    """K 上穿 D 且 K < 80（不在高位）⇒ 买；K 下穿 D 或 K > 85 ⇒ 卖。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close, high, low, _ = _arr(bars, i)
        if len(close) < 20:
            return 0.0
        k, d, _j = ind.kdj(high, low, close)
        if None in (k[i], d[i], k[i - 1], d[i - 1]):
            return 0.0
        if k[i] > d[i] and k[i - 1] <= d[i - 1] and k[i] < 80:
            return 1.0
        if (k[i] < d[i]) or k[i] > 85:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 5. 布林带下轨反弹 ----------------

def boll_rebound():
    """收盘跌破下轨后收回 ⇒ 买；触上轨 ⇒ 卖。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close = [b.close for b in bars[: i + 1]]
        if len(close) < 25:
            return 0.0
        up, mid, lo = ind.boll(close, 20)
        if None in (up[i], lo[i], close[i], close[i - 1], lo[i - 1]):
            return 0.0
        if close[i - 1] < lo[i - 1] and close[i] > lo[i]:
            return 1.0
        if close[i] >= up[i]:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 6. 放量突破 ----------------

def volume_breakout(lookback: int = 20, vol_mult: float = 1.8):
    """收盘突破前 N 日最高价且成交量 > N日均量×1.8 ⇒ 买；跌破 10 日线 ⇒ 卖。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        if i < lookback + 2:
            return 0.0
        close = [b.close for b in bars[: i + 1]]
        highs = [b.high for b in bars[: i + 1]]
        vols = [getattr(b, "volume", None) for b in bars[: i + 1]]
        c = close[i]
        if c is None:
            return 0.0
        prev_high = max(h for h in highs[i - lookback: i] if h is not None)
        vma = ind.sma(vols, lookback)
        if vma[i] is None or vols[i] is None:
            return 0.0
        if c > prev_high and vols[i] > vma[i] * vol_mult:
            return 1.0
        ma10 = ind.sma(close, 10)
        if ma10[i] is not None and c < ma10[i]:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 7. 均线多头排列 + 回踩买入 ----------------

def ma_alignment_pullback():
    """MA5>MA10>MA20>MA60（多头排列），且收盘回踩 MA10 附近（±2%）⇒ 买；
    跌破 MA20 ⇒ 卖。趋势中继策略。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        close = [b.close for b in bars[: i + 1]]
        if len(close) < 65:
            return 0.0
        m5, m10 = ind.sma(close, 5), ind.sma(close, 10)
        m20, m60 = ind.sma(close, 20), ind.sma(close, 60)
        if None in (m5[i], m10[i], m20[i], m60[i], close[i]):
            return 0.0
        bull = m5[i] > m10[i] > m20[i] > m60[i]
        near_ma10 = abs(close[i] - m10[i]) / m10[i] <= 0.02
        if bull and near_ma10:
            return 1.0
        if close[i] < m20[i]:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 8. 动量轮动（个股版：N日涨幅前段持有） ----------------

def momentum(n: int = 20, threshold: float = 0.05):
    """近 N 日涨幅 > threshold 且当前价在 MA20 上方 ⇒ 持有；动量转负 ⇒ 卖。"""
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        if i < n + 20:
            return 0.0
        close = [b.close for b in bars[: i + 1]]
        if close[i] is None or close[i - n] in (None, 0):
            return 0.0
        mom = close[i] / close[i - n] - 1
        ma20 = ind.sma(close, 20)
        if ma20[i] is None:
            return 0.0
        if mom > threshold and close[i] > ma20[i]:
            return 1.0
        if mom < 0:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 注册表 ----------------

STRATEGIES: dict[str, dict] = {
    "ma_cross": {
        "name": "双均线趋势", "fn": ma_cross,
        "desc": "MA5 上穿 MA20 且价在 MA20 上方持有，跌破离场。趋势跟随，胜率低但盈亏比高。",
        "params": {"fast": 5, "slow": 20},
    },
    "macd_cross": {
        "name": "MACD 金叉", "fn": macd_cross,
        "desc": "DIF 上穿 DEA 且在零轴上方买入，死叉离场。中期趋势。",
        "params": {},
    },
    "rsi_reversal": {
        "name": "RSI 超卖反弹", "fn": rsi_reversal,
        "desc": "RSI 从 30 下方回升买入，涨到 65 以上卖出。均值回归，适合震荡市。",
        "params": {"low_th": 30, "exit_th": 65},
    },
    "kdj_golden": {
        "name": "KDJ 金叉", "fn": kdj_golden,
        "desc": "K 上穿 D 且 K<80 买入，死叉或 K>85 卖出。短线波段。",
        "params": {},
    },
    "boll_rebound": {
        "name": "布林下轨反弹", "fn": boll_rebound,
        "desc": "跌破下轨后收回买入，触上轨卖出。震荡市抄底。",
        "params": {},
    },
    "volume_breakout": {
        "name": "放量突破", "fn": volume_breakout,
        "desc": "突破 20 日高点且放量 1.8 倍买入，跌破 MA10 卖出。突破跟随。",
        "params": {"lookback": 20, "vol_mult": 1.8},
    },
    "ma_pullback": {
        "name": "多头排列回踩", "fn": ma_alignment_pullback,
        "desc": "MA5>10>20>60 多头排列中回踩 MA10（±2%）买入，跌破 MA20 卖出。",
        "params": {},
    },
    "momentum": {
        "name": "动量持有", "fn": momentum,
        "desc": "近 20 日涨幅 >5% 且价在 MA20 上方持有，动量转负离场。",
        "params": {"n": 20, "threshold": 0.05},
    },
}


def get_strategy(key: str):
    if key not in STRATEGIES:
        raise ValueError(f"未知策略: {key}，可用: {list(STRATEGIES)}")
    return STRATEGIES[key]


def build(key: str, params: dict | None = None):
    """把注册表里的**工厂**实例化成可调用的策略函数。

    🔴 血证：注册表里的 "fn" 是工厂（ma_cross 返回闭包），
    直接 `STRATEGIES[key]["fn"](bars, i, ctx)` 会抛
    `ma_cross() takes from 0 to 2 positional arguments but 3 were given`。
    所有调用方一律走这里，别自己拼。
    """
    s = get_strategy(key)
    merged = dict(s.get("params") or {})
    merged.update(params or {})
    try:
        return s["fn"](**merged)
    except TypeError as e:
        raise ValueError(f"策略 {key} 参数不合法（{merged}）：{e}") from None


def last_signals(bars: Sequence[Bar], ctx: dict | None = None,
                 overrides: dict[str, dict] | None = None) -> list[dict]:
    """对序列最后一根给出全部策略的信号（详情页与择时页共用，避免两套口径）。

    策略抛异常时 signal=None + error 原文 —— 不伪造"空仓"，
    因为"策略算不出来"和"策略判断不持有"是完全不同的两件事。
    """
    if not bars:
        return []
    i = len(bars) - 1
    base = ctx or {"shares": 0, "entry": 0.0}
    out: list[dict] = []
    for key, s in STRATEGIES.items():
        try:
            fn = build(key, (overrides or {}).get(key))
            pos = fn(bars, i, base)
            signal = None if pos is None else ("持有" if pos > 0 else "空仓")
            err = None
        except Exception as e:  # noqa: BLE001 —— 单个策略坏掉不许拖垮整页
            signal, err = None, f"{type(e).__name__}: {e}"
        out.append({"key": key, "name": s["name"], "desc": s["desc"],
                    "params": s.get("params") or {},
                    "signal": signal, "error": err})
    return out
