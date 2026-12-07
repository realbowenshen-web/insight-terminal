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


def greed_temperature(breadth: dict | None, valuation_summary: dict | None = None,
                      hs300_closes: list[float] | None = None) -> dict:
    """贪婪温度（动态 N/6 分项合成，对齐洞见财富 App 诚实口径）。

    六分项：
      1. 市场广度（上涨家数占比）
      2. 涨停强度（涨停/(涨停+跌停)）
      3. 大涨扩散（涨≥5%/(涨≥5%+跌≤-5%)）
      4. 成交量能（两市成交额映射 0.5万亿~2.2万亿）
      5. 250日位置（沪深300在250日区间位置）
      6. 估值水位（低估指数占比反向映射：低估越少越贪婪）

    缺某分项时不补 0、按在场分项权重归一，并把 counted_parts 如实返回给界面。
    """
    parts: list[dict] = []

    def add(name: str, score: float | None, weight: float, evidence: str) -> None:
        if score is None:
            parts.append({"name": name, "score": None, "weight": weight,
                          "counted": False, "evidence": evidence})
            return
        clamped = max(0.0, min(100.0, float(score)))
        parts.append({"name": name, "score": round(clamped, 1), "weight": weight,
                      "counted": True, "evidence": evidence})

    b = (breadth or {}).get("breadth") if isinstance(breadth, dict) else None
    if isinstance(b, dict) and b.get("valid"):
        up_r = b.get("up_ratio")
        add("市场广度", up_r * 100.0 if up_r is not None else None, 0.22,
            f"涨 {b.get('up')} / 跌 {b.get('down')}")
        lu, ld = b.get("limit_up", 0), b.get("limit_down", 0)
        add("涨停强度", (lu / (lu + ld) * 100.0) if (lu + ld) > 0 else 50.0, 0.18,
            f"涨停 {lu} / 跌停 {ld}")
        u5, d5 = b.get("up_5pct", 0), b.get("down_5pct", 0)
        add("大涨扩散", (u5 / (u5 + d5) * 100.0) if (u5 + d5) > 0 else 50.0, 0.15,
            f"涨≥5% {u5} / 跌≤-5% {d5}")
        amt_yi = (breadth or {}).get("amount_in_yi")
        if amt_yi is not None and amt_yi > 0:
            # 5000亿 → 10分，22000亿 → 95分
            vol_score = 10.0 + (amt_yi - 5000.0) / 17000.0 * 85.0
            add("两市量能", vol_score, 0.15, f"成交额 {amt_yi:.0f} 亿")
        else:
            add("两市量能", None, 0.15, "无成交额数据")
    else:
        for nm, w in (("市场广度", 0.22), ("涨停强度", 0.18), ("大涨扩散", 0.15), ("两市量能", 0.15)):
            add(nm, None, w, "快照缺失")

    if hs300_closes and len(hs300_closes) >= 20:
        sl = hs300_closes[-250:]
        lo, hi, cur = min(sl), max(sl), sl[-1]
        pos = (cur - lo) / (hi - lo) * 100.0 if hi > lo else 50.0
        add("250日位置", pos, 0.15, f"沪深300 {cur:.1f}（区间 {lo:.0f}~{hi:.0f}）")
    else:
        add("250日位置", None, 0.15, "缺沪深300历史序列")

    grades = (valuation_summary or {}).get("grades") if isinstance(valuation_summary, dict) else None
    if isinstance(grades, dict) and sum(grades.values()) > 0:
        total_g = sum(grades.values())
        # 高估+偏高权重高、低估+偏低权重低
        v_score = (
            grades.get("高估", 0) * 100.0
            + grades.get("偏高", 0) * 75.0
            + grades.get("中性", 0) * 50.0
            + grades.get("偏低", 0) * 25.0
            + grades.get("低估", 0) * 5.0
        ) / total_g
        add("估值水位", v_score, 0.15,
            f"低估/偏低 {grades.get('低估', 0) + grades.get('偏低', 0)} / {total_g} 只")
    else:
        add("估值水位", None, 0.15, "缺全市场估值分布")

    counted = [p for p in parts if p["counted"]]
    if not counted:
        return {
            "score": None, "state": "无数据", "counted_parts": 0, "total_parts": 6,
            "title": "贪婪温度（暂无分项）", "parts": parts,
        }
    w_sum = sum(p["weight"] for p in counted)
    score = round(sum(p["score"] * p["weight"] for p in counted) / w_sum, 1)
    if score >= 75:
        state = "极度贪婪"
    elif score >= 60:
        state = "贪婪"
    elif score >= 40:
        state = "中性"
    elif score >= 25:
        state = "恐惧"
    else:
        state = "极度恐惧"
    n = len(counted)
    title = "贪婪温度（6 分项合成）" if n == 6 else f"贪婪温度（{n}/6 分项合成）"
    return {
        "score": score,
        "state": state,
        "counted_parts": n,
        "total_parts": 6,
        "title": title,
        "parts": parts,
    }


# 2026 年 A 股法定休市日（不含周末）
_HOLIDAYS_2026: dict[str, str] = {
    "2026-01-01": "元旦", "2026-01-02": "元旦",
    "2026-02-16": "春节", "2026-02-17": "春节", "2026-02-18": "春节",
    "2026-02-19": "春节", "2026-02-20": "春节", "2026-02-23": "春节",
    "2026-04-06": "清明节",
    "2026-05-01": "劳动节", "2026-05-04": "劳动节", "2026-05-05": "劳动节",
    "2026-06-19": "端午节",
    "2026-09-25": "中秋节",
    "2026-10-01": "国庆节", "2026-10-02": "国庆节", "2026-10-05": "国庆节",
    "2026-10-06": "国庆节", "2026-10-07": "国庆节",
}


def trading_calendar_status(now_bj=None) -> dict:
    """A 股交易日历与当前开闭市状态（北京墙钟）。"""
    from datetime import datetime, timedelta, timezone
    bj = timezone(timedelta(hours=8))
    now = now_bj or datetime.now(bj)
    ymd = now.strftime("%Y-%m-%d")
    wd = now.weekday()  # 0=Mon..6=Sun
    holiday = _HOLIDAYS_2026.get(ymd)
    is_trading_day = (wd < 5) and (holiday is None)
    hhmm = now.hour * 100 + now.minute

    if not is_trading_day:
        session = "休市"
        detail = f"法定节假日（{holiday}）" if holiday else "周末休市"
    elif 915 <= hhmm < 930:
        session = "集合竞价"
        detail = "开盘集合竞价 09:15-09:30"
    elif 930 <= hhmm < 1130:
        session = "早盘交易中"
        detail = "09:30-11:30 连续竞价"
    elif 1130 <= hhmm < 1300:
        session = "午间休市"
        detail = "13:00 恢复午盘交易"
    elif 1300 <= hhmm < 1500:
        session = "午盘交易中"
        detail = "13:00-15:00 连续竞价"
    elif hhmm < 915:
        session = "盘前"
        detail = "09:15 集合竞价 · 09:30 正式开盘"
    else:
        session = "已收盘"
        detail = "今日交易结束 · 可进行盘后扫描与复盘"

    # 近期即将到来的节假日
    upcoming = [
        {"date": d, "name": nm}
        for d, nm in sorted(_HOLIDAYS_2026.items())
        if d >= ymd
    ][:8]

    return {
        "date": ymd,
        "time": now.strftime("%H:%M:%S"),
        "weekday": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][wd],
        "is_trading_day": is_trading_day,
        "session": session,
        "detail": detail,
        "upcoming_holidays": upcoming,
    }
