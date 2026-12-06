"""择时：市场情绪温度计 + 个股/指数信号。

情绪指标全部从全市场快照实算（不引第三方"情绪值"），可复核：
涨跌家数、涨停/跌停数、成交额、量能变化、板块扩散度 → 合成 0~100 温度。
"""
from __future__ import annotations

from . import indicators as ind
from . import sources

# 涨跌停判定：按板块给阈值（主板 10%、创业/科创 20%、北交所 30%）
def _limit_threshold(code: str) -> float:
    if code.startswith(("300", "301", "688")):
        return 19.5
    if code.startswith(("8", "4")):
        return 29.0
    return 9.5


def breadth_from_rows(rows: list[dict]) -> dict:
    """由全市场快照算涨跌家数、涨跌停、成交额，合成情绪温度。

    纯函数：调用方传哪份快照，这里就按哪份算 —— 市场总览页的涨跌家数与
    涨幅榜必须来自同一份 rows，不能各拉一次（否则同屏两个数字会打架）。
    """
    if not rows:
        raise RuntimeError("全市场快照为空，无法计算情绪（不返回假的温度值）")

    up = down = flat = 0
    limit_up = limit_down = 0
    up5 = down5 = 0
    total_amount = 0.0
    valid = 0
    for r in rows:
        pct = r.get("change_pct")
        amt = r.get("amount")
        code = r.get("code") or ""
        if amt:
            total_amount += amt
        if pct is None:
            continue
        valid += 1
        if pct > 0:
            up += 1
        elif pct < 0:
            down += 1
        else:
            flat += 1
        if pct >= 5:
            up5 += 1
        elif pct <= -5:
            down5 += 1
        th = _limit_threshold(code)
        if pct >= th:
            limit_up += 1
        elif pct <= -th:
            limit_down += 1

    if valid == 0:
        raise RuntimeError("全市场没有一只有效涨跌幅，无法计算情绪")

    up_ratio = up / valid
    limit_ratio = (limit_up - limit_down) / max(1, limit_up + limit_down)

    # 温度合成（权重写明，便于复核与调整）：
    #   涨家数占比 50 分 + 涨跌停净值 30 分 + 大涨大跌净值 20 分
    score = up_ratio * 50 + (limit_ratio + 1) / 2 * 30 + \
        ((up5 - down5) / max(1, up5 + down5) + 1) / 2 * 20

    if score >= 75:
        state, advice = "过热", "情绪亢奋，追高风险大；已有仓位可考虑分批止盈"
    elif score >= 60:
        state, advice = "偏暖", "市场偏强，趋势策略可正常持仓"
    elif score >= 40:
        state, advice = "中性", "多空均衡，宜轻仓试错、等信号明确"
    elif score >= 25:
        state, advice = "偏冷", "赚钱效应弱，控制仓位、只做强势股"
    else:
        state, advice = "冰点", "普跌，空仓等待是最好的策略"

    return {
        "temperature": round(score, 1),
        "state": state,
        "advice": advice,
        "breadth": {
            "up": up, "down": down, "flat": flat, "valid": valid,
            "up_ratio": round(up_ratio, 4),
            "up_5pct": up5, "down_5pct": down5,
            "limit_up": limit_up, "limit_down": limit_down,
        },
        "total_amount": round(total_amount, 2),
        "amount_in_yi": round(total_amount / 1e8, 1),
        "source_note": "由全市场快照实时计算，非第三方情绪值",
    }


def market_breadth() -> dict:
    """自行取全市场快照后计算（独立调用入口）。"""
    return breadth_from_rows(sources.fetch_all_a_shares())


def index_timing(index_code: str = "000001", index_market: str = "sh") -> dict:
    """对指数跑多策略，给出「几个策略当前看多」的择时结论。"""
    from .strategies import STRATEGIES, build
    from .backtest import Bar

    krows, src = sources.fetch_kline_daily(index_code, index_market, limit=300)
    bars = [
        Bar(date=k.date, open=k.open or 0, close=k.close or 0,
            high=k.high or 0, low=k.low or 0, volume=k.volume,
            prev_close=None)
        for k in krows if k.close is not None
    ]
    if len(bars) < 65:
        raise RuntimeError(f"指数数据不足（{len(bars)} 根）")

    i = len(bars) - 1
    views = []
    for key, s in STRATEGIES.items():
        try:
            pos = build(key)(bars, i, {"shares": 0, "entry": 0.0})
        except Exception:  # noqa: BLE001 —— 单个策略坏掉不拖垮择时页
            pos = None
        views.append({"key": key, "name": s["name"],
                      "bullish": (pos or 0) > 0 if pos is not None else None})
    valid = [v for v in views if v["bullish"] is not None]
    bullish = sum(1 for v in valid if v["bullish"])
    ratio = bullish / len(valid) if valid else None

    if ratio is None:
        stance = "无法判定"
    elif ratio >= 0.75:
        stance = "多数策略看多"
    elif ratio >= 0.5:
        stance = "偏多"
    elif ratio >= 0.25:
        stance = "偏空"
    else:
        stance = "多数策略看空"

    # 均线位置（最直观的趋势判断）
    close = [b.close for b in bars]
    m20, m60 = ind.sma(close, 20), ind.sma(close, 60)
    return {
        "index": index_code, "source": src, "bars": len(bars),
        "fqt": sources.fqt_of(src),
        "last_close": round(close[-1], 2),
        "ma20": round(m20[-1], 2) if m20[-1] else None,
        "ma60": round(m60[-1], 2) if m60[-1] else None,
        "above_ma20": (close[-1] > m20[-1]) if m20[-1] else None,
        "above_ma60": (close[-1] > m60[-1]) if m60[-1] else None,
        "bullish_count": bullish, "total_strategies": len(valid),
        "bullish_ratio": round(ratio, 3) if ratio is not None else None,
        "stance": stance,
        "views": views,
    }


def stock_signal(code: str, market: str) -> dict:
    """对单只股票给出全部策略的当前信号 + 关键指标，供详情页展示。"""
    from .strategies import STRATEGIES, build
    from .backtest import Bar

    krows, src = sources.fetch_kline_daily(code, market, limit=300)
    bars = [
        Bar(date=k.date, open=k.open or 0, close=k.close or 0,
            high=k.high or 0, low=k.low or 0, volume=k.volume)
        for k in krows if k.close is not None
    ]
    if len(bars) < 65:
        raise RuntimeError(f"数据不足（{len(bars)} 根），无法给出信号")

    i = len(bars) - 1
    signals = []
    for key, s in STRATEGIES.items():
        try:
            pos = build(key)(bars, i, {"shares": 0, "entry": 0.0})
        except Exception:  # noqa: BLE001
            pos = None
        signals.append({"key": key, "name": s["name"],
                        "signal": ("持有" if pos and pos > 0 else "空仓")
                        if pos is not None else "无法判定"})

    close = [b.close for b in bars]
    high = [b.high for b in bars]
    low = [b.low for b in bars]
    vol = [b.volume for b in bars]
    allind = ind.compute_all(close, high, low, vol)
    last = {k: (round(v[-1], 4) if v and v[-1] is not None else None)
            for k, v in allind.items() if k not in ("dif", "dea", "macd_hist",
                                                    "boll_upper", "boll_mid", "boll_lower")}
    last["dif"] = round(allind["dif"][-1], 4) if allind["dif"][-1] is not None else None
    last["dea"] = round(allind["dea"][-1], 4) if allind["dea"][-1] is not None else None
    last["boll_upper"] = round(allind["boll_upper"][-1], 2) if allind["boll_upper"][-1] else None
    last["boll_lower"] = round(allind["boll_lower"][-1], 2) if allind["boll_lower"][-1] else None

    return {"code": code, "source": src, "bars": len(bars),
            "last_close": round(close[-1], 2), "indicators": last,
            "signals": signals}
