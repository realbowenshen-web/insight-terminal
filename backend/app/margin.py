"""个股两融：杠杆资金在这一只票上的态度。

口径四条，全部会改变界面上的读法：

1. **金额一律元。** 融资余额 144 亿在源里就是 `14430769948`。接口层不先除成
   「亿」—— 前端 `money()` 统一降档，否则「两融余额 / 组合市值 / 成交额」
   三处各写一套换算，迟早对不上。
2. **`RZYEZB` 是百分数**（`0.763` 表示融资余额占流通市值的 0.763%）。
   源里已经是百分数，再乘 100 会变成 76%。本仓在财报的 ROE 上踩过同款坑。
3. **3/5/10 日是源方的滚动合计**，不是我们按日累加。停牌、非交易日附近两种
   算法会不等，所以一律读源字段，不自己算。
4. **两融标的是「不适用」，不是「取不到」。** 非两融标的源返回
   `success=false` + `message="返回数据为空"`（实测 603999），
   这时给 `applicable=False`；报表配置写错、HTTP/协议失败才抛 `SourceError`。
   把「不适用」报成取数失败，用户会当成网络问题反复刷新。
"""
from __future__ import annotations

from typing import Any

from .sources import SourceError, _datacenter_rows, _get_json, _num

#: 东财数据中心「个股融资融券明细」。同族的 `RPTA_RZRQ_LSHJ` 是**市场合计**
#: （regime.py 的两融情绪用它），两张报表不能混用：
#: 一个回答「这只票被杠杆资金怎么对待」，一个回答「全市场杠杆水位」。
RZRQ_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
RZRQ_REPORT = "RPTA_WEB_RZRQ_GGMX"

#: 单页上限。20 个交易日足够看趋势，也够算「连买几天」。
MAX_DAYS = 60


def _day(v: Any) -> str | None:
    s = str(v or "")[:10]
    return s or None


def _row(r: dict) -> dict:
    """源行 → 归一化一行。字段名按业务命名，不照抄源方的缩写。

    源字段对照（写在这里，省下以后再去猜）：
    `RZYE` 融资余额 / `RZMRE` 融资买入额 / `RZCHE` 融资偿还额 /
    `RZJME` 融资净买入 / `RQYL` 融券余量(股) / `RQYE` 融券余额 /
    `RZRQYE` 两融余额 / `RZYEZB` 融资余额占流通市值% / `SZ` 流通市值 /
    `SPJ` 收盘价 / `ZDF` 涨跌幅。
    """
    return {
        "date": _day(r.get("DATE")),
        "close": _num(r.get("SPJ")),
        "change_pct": _num(r.get("ZDF")),
        "fin_balance": _num(r.get("RZYE")),
        "fin_buy": _num(r.get("RZMRE")),
        "fin_repay": _num(r.get("RZCHE")),
        "fin_net": _num(r.get("RZJME")),
        "fin_net_3d": _num(r.get("RZJME3D")),
        "fin_net_5d": _num(r.get("RZJME5D")),
        "fin_net_10d": _num(r.get("RZJME10D")),
        "short_volume": _num(r.get("RQYL")),
        "short_balance": _num(r.get("RQYE")),
        "short_net_volume": _num(r.get("RQJMG")),
        "total_balance": _num(r.get("RZRQYE")),
        "fin_balance_pct_cap": _num(r.get("RZYEZB")),
        "float_cap": _num(r.get("SZ")),
    }


def stock_margin(code: str, market: str, days: int = 20) -> dict:
    """个股两融序列（新→旧）+ 一段趋势摘要。

    `days` 上限 60：再长就是「两年前的两融余额」，与当前判断无关，只会让
    页面变长。截断不静默 —— `requested` 与 `returned` 都回传。
    """
    days = max(1, min(int(days), MAX_DAYS))
    data = _get_json(RZRQ_URL, {
        "reportName": RZRQ_REPORT,
        "columns": "ALL",
        "filter": f'(SCODE="{code}")',
        "pageNumber": 1,
        "pageSize": days,
        "sortColumns": "DATE",
        "sortTypes": -1,
        "source": "WEB",
        "client": "WEB",
    }, "eastmoney_datacenter")

    rows = _datacenter_rows(data, "eastmoney_datacenter")
    rows = [_row(r) for r in rows]
    rows = [r for r in rows if r["date"]]
    if not rows:
        # 空集 ≠ 故障：源对非两融标的就是这么答的（`success=false` +
        # 「返回数据为空」）。`_datacenter_rows` 已经把真故障抛出去了，
        # 能走到这里的空集才是「这只票本来就没有两融」。
        return {
            "code": code, "market": market, "applicable": False,
            "reason": "该标的不是融资融券标的（源方无两融明细）",
            "rows": [], "latest": None, "trend": None,
            "requested": days, "returned": 0,
            "source": "eastmoney_datacenter",
        }

    rows.sort(key=lambda r: r["date"], reverse=True)
    latest = rows[0]
    # 趋势用整段窗口，不用「最近 5 天」：窗口短到 5 天，一次大额偿还就能
    # 把方向读反。三个口径（余额变化 / 累计净买入 / 净买入天数）一起给，
    # 是因为单一指标都会骗人 —— 余额可能被涨跌带来的市值变化推高。
    first = rows[-1]
    bal_delta = (None if latest["fin_balance"] is None or first["fin_balance"] is None
                 else latest["fin_balance"] - first["fin_balance"])
    nets = [r["fin_net"] for r in rows if r["fin_net"] is not None]
    trend = {
        "window": len(rows),
        "from": first["date"],
        "to": latest["date"],
        "fin_balance_change": bal_delta,
        "fin_balance_change_pct": (
            None if bal_delta is None or not first["fin_balance"]
            else round(bal_delta / first["fin_balance"] * 100, 4)),
        "fin_net_sum": round(sum(nets), 2) if nets else None,
        "net_positive_days": sum(1 for v in nets if v > 0),
        "net_negative_days": sum(1 for v in nets if v < 0),
        # 连续净买入（或连续净卖出）天数，从最近一天往回数。0 表示方向不稳。
        "streak": _streak(nets),
    }
    return {
        "code": code, "market": market, "applicable": True, "reason": None,
        "rows": rows, "latest": latest, "trend": trend,
        "requested": days, "returned": len(rows),
        "source": "eastmoney_datacenter",
        "notes": [
            "金额单位：元；占流通市值比例为百分数",
            "3/5/10 日为源方滚动合计，非本平台按日累加",
        ],
    }


def _streak(nets: list[float]) -> int:
    """从最近一天往回数的连续同向天数。正数=连续净买入，负数=连续净卖出。

    `nets` 是**新→旧**。零值视为中断：净买入恰好为 0 的那天既不是买入
    也不是卖出，把它算进任何一边都会让「连买 6 天」变成假话。
    """
    if not nets:
        return 0
    sign = 1 if nets[0] > 0 else -1 if nets[0] < 0 else 0
    if sign == 0:
        return 0
    n = 0
    for v in nets:
        if (v > 0 and sign > 0) or (v < 0 and sign < 0):
            n += 1
        else:
            break
    return n * sign


def applicable(code: str, market: str) -> tuple[bool, str]:
    """给调用方一个便宜的预判：两融只对 A 股股票有意义。

    指数/ETF/场外基金没有两融明细，直接判「不适用」比打一次网络请求更诚实，
    也省掉一次必然失败的调用。
    """
    if market == "of":
        return False, "场外基金没有两融数据"
    return True, ""
