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


# ---------------- 通达信口径工具 ----------------

def _tqsma(values: Sequence[float | None], n: int, m: int = 1) -> list[float | None]:
    """通达信 SMA(X,N,M)：`Y = (M*X + (N-M)*Y') / N`，**递归**加权。

    不能用普通 `sma()` 顶替：普通均值是等权窗口，递归 SMA 带记忆，
    两者算出来的动能值能差十几个点，穿越阈值的位置整段错位。
    """
    out: list[float | None] = []
    prev: float | None = None
    for v in values:
        if v is None:
            out.append(prev)
            continue
        prev = v if prev is None else (m * v + (n - m) * prev) / n
        out.append(prev)
    return out


def _hhv(values: Sequence[float | None], n: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        if i + 1 < n:
            out.append(None)
            continue
        win = values[i + 1 - n: i + 1]
        out.append(None if any(v is None for v in win) else max(win))  # type: ignore[arg-type]
    return out


def _llv(values: Sequence[float | None], n: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        if i + 1 < n:
            out.append(None)
            continue
        win = values[i + 1 - n: i + 1]
        out.append(None if any(v is None for v in win) else min(win))  # type: ignore[arg-type]
    return out


def _rsv(high: Sequence[float | None], low: Sequence[float | None],
         close: Sequence[float | None], n: int) -> list[float | None]:
    """RSV = (C - LLV(L,N)) / (HHV(H,N) - LLV(L,N)) × 100。

    分母为 0（恒价 / 全零成交）时取 50（中性），与 App 的除法保护一致：
    否则 RSV 恒为 0，KD 跟着贴地，会连片误报"坑底"。
    """
    hi, lo = _hhv(high, n), _llv(low, n)
    out: list[float | None] = []
    for i in range(len(close)):
        h, l, c = hi[i], lo[i], close[i]
        if h is None or l is None or c is None:
            out.append(None)
            continue
        rng = h - l
        out.append(50.0 if rng == 0 else (c - l) / rng * 100)
    return out


def _ok_vol(vol: Sequence[float | None], i: int) -> bool:
    """成交量为 0 的僵尸标的不出信号。

    None 不等于 0：源没给量是"不知道"，不是"没成交"，不能当成过滤掉。
    """
    return vol[i] is None or vol[i] > 0


# ---------------- 9. 趋势拐点（App 内置·力度指标） ----------------

def trend_pivot(bottom: float = 10, top: float = 80):
    """动能值穿越进入底部区（< bottom）买入，穿越进入顶部区（> top）卖出。

    判据来自洞见财富 App 的「力度指标」原公式：EMA(C,11)/EMA(C,4) 定多空，
    RSV(34)→SMA(RSV,5,1)→EMA(·,2) 得平滑动能。**穿越式**触发：
    进入区间当天报一次，区间内不重复报，所以不会在底部磨一整个月天天喊买。
    """
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        if i < 40:
            return 0.0
        close = [b.close for b in bars[: i + 1]]
        high = [b.high for b in bars[: i + 1]]
        low = [b.low for b in bars[: i + 1]]
        vol = [getattr(b, "volume", None) for b in bars[: i + 1]]
        smooth = ind.ema(_tqsma(_rsv(high, low, close, 34), 5, 1), 2)
        cur, prev = smooth[i], smooth[i - 1]
        if cur is None or prev is None:
            return 0.0
        if cur < bottom <= prev and _ok_vol(vol, i):
            return 1.0
        if cur > top >= prev:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 10. 情绪顶底（App 内置·情绪模块） ----------------

def sentiment_turn(n: int = 60, smooth: int = 6, midline: float = 50):
    """情绪值从底部拐头上行且仍在 50 下方买入；从顶部拐头下行且仍在 50 上方卖出。

    情绪值 = MA((C-LLV(L,N))/(HHV(H,N)-LLV(L,N))×100, smooth)，衡量价格在
    近 N 根区间里的相对位置。只在 **50 以下的拐头** 买 —— 那是"跌势里第一次转身"，
    不是追高；50 以上的拐头则是顶部第一根松动的K线。
    """
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        if i < n + 2:
            return 0.0
        close = [b.close for b in bars[: i + 1]]
        high = [b.high for b in bars[: i + 1]]
        low = [b.low for b in bars[: i + 1]]
        vol = [getattr(b, "volume", None) for b in bars[: i + 1]]
        emo = ind.sma(_rsv(high, low, close, n), smooth)
        a, b = emo[i], emo[i - 1]
        if a is None or b is None:
            return 0.0
        if a > b and a < midline and _ok_vol(vol, i):
            return 1.0
        if a < b and a > midline:
            return 0.0
        return 1.0 if ctx.get("shares", 0) else 0.0
    return fn


# ---------------- 11. KD 极值反弹（App 内置·坑底拐点） ----------------

def kd_extreme(n: int = 98, m1: int = 3, m2: int = 3,
               low: float = 5, high: float = 95):
    """KD 在坑底首次抬头的那个点买入，在顶部首次回落时卖出。

    App 里这条判据跑在分时序列上（一天 240 根）；桌面端把它跑在日线上，
    N=98 就成了约五个月的慢速 KD —— 判据本身没改，押的仍是"探底后第一次
    转身"，只是时间尺度是"天"而不是"分钟"。

    只认**第一次**抬头：`REF(KD,1) <= REF(KD,2)` 要求前一根还在往下探，
    所以同一个坑里只报一次，不会在底部横盘时反复触发。
    """
    def fn(bars: Sequence[Bar], i: int, ctx: dict) -> float:
        if i < n + 5:
            return 0.0
        close = [b.close for b in bars[: i + 1]]
        hi = [b.high for b in bars[: i + 1]]
        lo = [b.low for b in bars[: i + 1]]
        vol = [getattr(b, "volume", None) for b in bars[: i + 1]]
        rsv = _rsv(hi, lo, close, n)
        k = _tqsma(rsv, m1, 1)
        d = _tqsma(k, m2, 1)
        kd = _tqsma([None if (a is None or b is None) else (a + b) / 2
                     for a, b in zip(k, d)], 5, 1)
        v0, v1, v2 = kd[i], kd[i - 1], kd[i - 2]
        if v0 is None or v1 is None or v2 is None:
            return 0.0
        up = v1 < low and v1 <= v2 and v0 > v1 and _ok_vol(vol, i)
        down = v1 > high and v1 >= v2 and v0 < v1
        if up:
            return 1.0
        if down:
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
    "trend_pivot": {
        "name": "趋势拐点", "fn": trend_pivot,
        "desc": "动能值（RSV34→SMA5→EMA2）跌进底部区买入、冲进顶部区卖出。"
                "只在穿越当天触发一次，适合抄底不追高。",
        "params": {"bottom": 10, "top": 80},
        "origin": "洞见财富 App · 力度指标",
    },
    "sentiment_turn": {
        "name": "情绪顶底", "fn": sentiment_turn,
        "desc": "情绪值（价格在 60 日区间中的位置，6 日均）在 50 下方拐头向上买入，"
                "在 50 上方拐头向下卖出。抓的是转折的第一根，不是最低点。",
        "params": {"n": 60, "smooth": 6, "midline": 50},
        "origin": "洞见财富 App · 情绪模块",
    },
    "kd_extreme": {
        "name": "KD 极值反弹", "fn": kd_extreme,
        "desc": "慢速 KD 在坑底首次抬头买入、顶部首次回落卖出；同一个坑只报一次。"
                "日线上 N=98 约等于五个月的窗口。",
        "params": {"n": 98, "m1": 3, "m2": 3, "low": 5, "high": 95},
        "origin": "洞见财富 App · 分时KD 极值拐点",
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


def events(bars: Sequence[Bar], key: str, overrides: dict | None = None,
           limit: int = 20, lookahead: int = 5) -> dict:
    """逐根跑策略，把仓位 0→1 记为买点、1→0 记为卖点，给出最近的触发明细。

    为什么不是只给"当前持有/空仓"：一个信号策略有没有用，用户要看的是
    "上次触发在哪天、当时什么价、之后涨了没有"。只报当前状态等于让用户
    自己每天来盯，那还不如不做。

    触发后不足 `lookahead` 根的，`after` 为 None —— 不拿"至今涨幅"冒充
    "5 日后涨幅"，两者是不同的问题。
    """
    fn = build(key, overrides)
    ctx = {"shares": 0, "entry": 0.0}
    rows: list[dict] = []
    prev = 0.0
    for i in range(len(bars)):
        pos = fn(bars, i, ctx)
        pos = 0.0 if pos is None else float(pos)
        if pos > 0 and prev <= 0:
            side = "buy"
        elif pos <= 0 and prev > 0:
            side = "sell"
        else:
            prev = pos
            continue
        b = bars[i]
        after = None
        j = i + lookahead
        if j < len(bars) and b.close:
            after = bars[j].close / b.close - 1
        rows.append({
            "date": b.date, "side": side, "price": b.close,
            "after": after, "lookahead": lookahead,
        })
        prev = pos
    return {
        "strategy": key, "name": STRATEGIES[key]["name"],
        "params": {**(STRATEGIES[key].get("params") or {}), **(overrides or {})},
        "total": len(rows),
        "events": rows[-limit:][::-1],   # 最近的在前
        # 只看已满 lookahead 的那些，未到期的不能算进胜率
        "hit_rate": _hit_rate(rows),
        "lookahead": lookahead,
    }


def _hit_rate(rows: list[dict]) -> float | None:
    """买点后 N 根上涨的占比。卖出不算在里面：它衡量的是"跑对了没有"，
    与"买点准不准"是两件事，混在一起算会得出没有意义的数。"""
    done = [r["after"] for r in rows if r["side"] == "buy" and r["after"] is not None]
    if not done:
        return None
    return sum(1 for x in done if x > 0) / len(done)
