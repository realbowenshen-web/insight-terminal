"""逐笔成交：今天这一只票，钱是一笔一笔怎么进来的。

口径四条：

1. **只有当日。** 源方只保留当天逐笔，隔日清空。所以这里没有「历史逐笔」，
   想看昨天的只能看分钟线 —— 界面上必须说清楚，否则用户会以为数据丢了。
2. **方向是源方给的主动买卖标记**（`2`=主动买、`1`=主动卖、其它=中性/集合竞价）。
   不按价格涨跌去反推方向：价格没变的那一笔也有主动方。
3. **成交额按「1 手 = 100 股」估算。** 主板与创业板都是 100 股/手；科创板
   交易单位是 200 股起、按股递增，源方给的数量口径未必是手 —— 所以科创板
   只报手数与方向，不报金额（宁可少一个数，不给一个错数）。
4. **大单阈值按该股自己的中位数定**，不写死 100 万。股价 5 元和 1500 元的
   「大单」不是一个量级，写死阈值等于给低价股永远判「没有大单」。
"""
from __future__ import annotations

from typing import Any

from .sources import SourceError, _get_json, _num

TICK_URL = "https://push2.eastmoney.com/api/qt/stock/details/get"

#: 源方单次最多给 3000 笔；再多对「今天钱怎么进的」没有增量信息。
MAX_TICKS = 3000
#: 默认给 400 笔：够看清最近半小时的节奏，也不至于把面板拉成一条长龙。
DEFAULT_TICKS = 400


def _secid(code: str, market: str) -> str:
    return f"{1 if market == 'sh' else 0}.{code}"


def _is_star(code: str) -> bool:
    """科创板（688/689）：交易单位 200 股起、按股递增，手数口径不可靠。"""
    return code.startswith(("688", "689"))


def _row(raw: str) -> dict | None:
    """`13:13:55,1511.60,5,4,2` → 一行。

    字段依次是：时间 / 价格 / 成交量(手) / 成交笔数 / 方向。
    """
    parts = raw.split(",")
    if len(parts) < 5:
        return None
    t, price, lots, deals, direction = parts[0], _num(parts[1]), _num(parts[2]), _num(parts[3]), parts[4]
    if price is None or lots is None or lots <= 0:
        return None
    d = direction.strip()
    side = "buy" if d == "2" else "sell" if d == "1" else "neutral"
    return {
        "time": t,
        "price": price,
        "lots": lots,
        "deals": deals,
        "side": side,
        "amount": None,   # 由调用方按板块决定填不填
    }


def stock_ticks(code: str, market: str, limit: int = DEFAULT_TICKS) -> dict:
    """当日逐笔 + 主动买卖统计。行按时间**升序**（最新在最后）。"""
    limit = max(50, min(int(limit), MAX_TICKS))
    data = _get_json(TICK_URL, {
        "secid": _secid(code, market),
        "fields1": "f1,f2,f3,f4",
        "fields2": "f51,f52,f53,f54,f55",
        "pos": f"-{limit}",
    }, "eastmoney")
    raw = ((data.get("data") or {}).get("details") or []) if isinstance(data, dict) else []
    rows = [r for r in (_row(x) for x in raw) if r]
    if not rows:
        # 空集有两种：未开盘 / 停牌 / 非交易时段。都不是故障，如实说。
        raise SourceError("eastmoney", "源方没有返回任何逐笔（未开盘、停牌或非交易日）")

    rows.sort(key=lambda r: r["time"])
    star = _is_star(code)
    if not star:
        for r in rows:
            r["amount"] = round(r["price"] * r["lots"] * 100, 2)

    # 大单阈值：该股自己的中位数 ×20，且不低于 50 手。中位数在 0 附近时
    # 退化到「不低于 50 手」，避免阈值小到把所有成交都算成大单。
    lots_sorted = sorted(r["lots"] for r in rows)
    median = lots_sorted[len(lots_sorted) // 2]
    threshold = max(50.0, median * 20)

    buy = [r for r in rows if r["side"] == "buy"]
    sell = [r for r in rows if r["side"] == "sell"]
    neutral = [r for r in rows if r["side"] == "neutral"]
    big = [r for r in rows if r["lots"] >= threshold]

    def _sum(key: str, items: list[dict]) -> float | None:
        if star or not items:
            return None
        return round(sum(r[key] for r in items if r[key] is not None), 2)

    total_lots = sum(r["lots"] for r in rows)
    stats = {
        "window": {"from": rows[0]["time"], "to": rows[-1]["time"]},
        "buy_lots": sum(r["lots"] for r in buy),
        "sell_lots": sum(r["lots"] for r in sell),
        "neutral_lots": sum(r["lots"] for r in neutral),
        "buy_amount": _sum("amount", buy),
        "sell_amount": _sum("amount", sell),
        "net_amount": (None if star else round(
            sum(r["amount"] for r in buy if r["amount"] is not None)
            - sum(r["amount"] for r in sell if r["amount"] is not None), 2)),
        "buy_ratio": round(sum(r["lots"] for r in buy) / total_lots, 4) if total_lots else None,
        "big_threshold_lots": threshold,
        "big_count": len(big),
        "big_lots": sum(r["lots"] for r in big),
        "big_buy_lots": sum(r["lots"] for r in big if r["side"] == "buy"),
        "big_sell_lots": sum(r["lots"] for r in big if r["side"] == "sell"),
        "median_lots": median,
    }

    notes = [
        "逐笔只保留当日，隔日清空；看历史请用分钟线",
        "方向是源方的主动买卖标记，不是按涨跌反推",
    ]
    if star:
        notes.append("科创板交易单位为 200 股起、按股递增，这里只给手数与方向，不给金额")
    else:
        notes.append("成交额按 1 手 = 100 股估算")
    notes.append(f"大单＝单笔不低于 {threshold:g} 手（该股逐笔中位数 {median:g} 手的 20 倍，且不低于 50 手）")

    return {
        "code": code, "market": market,
        "rows": rows,
        "stats": stats,
        "requested": limit, "returned": len(rows),
        "source": "eastmoney_push2",
        "notes": notes,
    }
