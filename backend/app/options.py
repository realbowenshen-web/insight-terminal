"""ETF 期权：T 型报价 + 认沽认购比 + 最痛点位。

口径五条：

1. **三个字段三种定点位数，别用同一个除数。**
   `f2=219` 是 0.0219 元/份（÷10000）、`f161=2898` 是 2.898 元行权价（÷1000）、
   `f3=-1396` 是 -13.96%（÷100）。用同一个除数会把平价认购显示成 2.19 元 ——
   而 50ETF 现价才 2.891，界面上一眼就是错的；但若只看远月合约，又会像"只是贵"。
2. **认购与认沽是两个请求**（`spt=9` / `spt=10`），不是一个列表里的两半。
   只取一个会得到「PCR = 0」这种看着正常、其实错一半的结论。
3. **没有隐含波动率与希腊字母。** 源方那几列给的是 `-`。IV 要用 Black-Scholes
   反解，需要无风险利率、分红率与精确到期时间 —— 拿不到就**不编**，
   界面上明确写「源方未提供」。
4. **PCR 用持仓量算，不成交量。** 成交量里当天到期的合约会异常放大，
   持仓量才代表真实头寸。
5. **最痛点位**只用持仓量算：对每个行权价 K，把全部认购与认沽的持仓按
   `max(0, S-K)` / `max(0, K-S)` 加权求和，取总赔付最小的那个 K。
   与合约乘数无关，所以不需要假设乘数。
"""
from __future__ import annotations

from typing import Any

from .sources import SourceError, _get_json, _num

OPTION_URL = "https://push2.eastmoney.com/api/qt/slist/get"

#: 有 ETF 期权的标的。深市代码以 1 开头，沪市 5 开头。
UNDERLYINGS: dict[str, str] = {
    "510050": "上证 50ETF",
    "510300": "沪深 300ETF",
    "510500": "中证 500ETF",
    "588000": "科创 50ETF",
    "159915": "创业板 ETF",
    "159919": "沪深 300ETF（深）",
}


def _market(code: str) -> str:
    return "sh" if code.startswith("5") else "sz"


def _side(code: str, spt: str) -> list[dict]:
    """取一侧（认购/认沽）的全部合约。"""
    data = _get_json(OPTION_URL, {
        "spt": spt, "fltt": "1", "invt": "2",
        "fields": "f2,f3,f4,f5,f12,f13,f14,f108,f161",
        "secid": f"{1 if _market(code) == 'sh' else 0}.{code}",
        "pn": "1", "pz": "400", "po": "1", "wbp2u": "|0|0|0|1",
    }, "eastmoney")
    diff = (data.get("data") or {}).get("diff") or {}
    items = list(diff.values()) if isinstance(diff, dict) else diff
    out = []
    for x in items:
        if not isinstance(x, dict):
            continue
        strike = _num(x.get("f161"))
        name = str(x.get("f14") or "")
        if strike is None or not name:
            continue
        out.append({
            "code": str(x.get("f12") or ""),
            "name": name,
            "month": _month(name),
            # 价格与涨跌都要除以 1000 / 100：源里是整数化的定点数
            # 价格与涨跌额都是 ÷10000 的定点数（f2=219 → 0.0219 元/份）；
            # 涨跌幅是 ÷100 的百分数；行权价是 ÷1000。三者不同，见模块说明。
            "price": None if _num(x.get("f2")) is None else round(_num(x.get("f2")) / 10000, 5),
            "change_pct": None if _num(x.get("f3")) is None else round(_num(x.get("f3")) / 100, 4),
            "change": None if _num(x.get("f4")) is None else round(_num(x.get("f4")) / 10000, 5),
            "volume": _num(x.get("f5")),
            "open_interest": _num(x.get("f108")),
            "strike": round(strike / 1000, 4),
        })
    return out


def _month(name: str) -> str | None:
    """从合约名里取到期月份：`50ETF购12月2751A` → `12月`。

    只到月份，因为源方没有给到期日；写一个猜的日期比不给更糟。
    """
    import re
    m = re.search(r"(\d{1,2})月", name)
    return f"{m.group(1)}月" if m else None


def _front_month(months: list[str]) -> str | None:
    """最近到期的那个月份。

    合约名只有「几月」没有年份，而源方只列仍在交易的合约 —— 所以「最近」
    要按「距今最少个月」算：今天 12 月时，1 月才是最近的一档，不是 1 < 12
    就取 1 这么简单。
    """
    import datetime as _dt
    # 不用 ZoneInfo("Asia/Shanghai")：Windows 自带的 Python 没有 IANA 时区库，
    # 会抛 ZoneInfoNotFoundError（CI Windows job 真红过）。A 股一律按北京时间，
    # 与 main.py 的 BJ = timezone(timedelta(hours=8)) 同一口径，无需 tzdata 依赖。
    now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8)))
    best, best_gap = None, None
    for m in months:
        try:
            num = int(m.replace("月", ""))
        except ValueError:
            continue
        gap = (num - now.month) % 12
        # 当月合约在到期日（第四个周三）之前仍在交易，源方也只列还活着的合约 ——
        # 所以「gap=0」就是最近的一档，不能把它推到 12 个月后。
        if best_gap is None or gap < best_gap:
            best, best_gap = m, gap
    return best


def _max_pain(chain: list[dict]) -> float | None:
    """最痛点位：让期权买方总内在价值最小的行权价（按持仓量加权）。"""
    strikes = [r["strike"] for r in chain]
    if not strikes:
        return None
    best, best_pain = None, None
    for k in strikes:
        pain = 0.0
        for r in chain:
            c, p = r.get("call"), r.get("put")
            if c and c.get("open_interest"):
                pain += max(0.0, k - c["strike"]) * c["open_interest"]
            if p and p.get("open_interest"):
                pain += max(0.0, p["strike"] - k) * p["open_interest"]
        if best_pain is None or pain < best_pain:
            best, best_pain = k, pain
    return best


def option_chain(code: str) -> dict:
    """一只 ETF 的期权 T 型报价（含 DuckDB 持久化快照备灾兜底）。"""
    if code not in UNDERLYINGS:
        raise SourceError("eastmoney", f"没有 {code} 的 ETF 期权；可用：{list(UNDERLYINGS)}")

    from . import resilience
    import time as _time
    ck = f"option_chain:{code}"
    t0 = _time.perf_counter()
    try:
        calls = _side(code, "9")
        puts = _side(code, "10")
        if not calls and not puts:
            raise SourceError("eastmoney", "认购与认沽都为空（非交易日或源方异常）")
        resilience.record_success("eastmoney", (_time.perf_counter() - t0) * 1000.0)
    except SourceError as e:
        resilience.record_failure("eastmoney", str(e))
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict) and cached[0].get("chain"):
            snap = dict(cached[0])
            snap["source"] = f"eastmoney_push2(备灾快照 {str(cached[2] or '')[:16]})"
            return snap
        raise

    by_strike: dict[tuple[str, float], dict] = {}
    for c in calls:
        by_strike.setdefault((c["month"] or "", c["strike"]),
                             {"month": c["month"], "strike": c["strike"],
                              "call": None, "put": None})["call"] = c
    for p in puts:
        by_strike.setdefault((p["month"] or "", p["strike"]),
                             {"month": p["month"], "strike": p["strike"],
                              "call": None, "put": None})["put"] = p

    months = sorted({m for m in (_month(x["name"]) for x in calls + puts) if m},
                    key=lambda s: int(s.replace("月", "")))
    order = {m: i for i, m in enumerate(months)}
    # 🔴 排序键必须是（月份, 行权价）。只按行权价排，不同到期月的同价位合约
    # 会挤进同一行，后写的把先写的覆盖掉 —— 表看着正常，价格却是别的月份。
    chain = sorted(by_strike.values(), key=lambda r: (order.get(r["month"] or "", 99), r["strike"]))

    # 标的现价：用来标平值与实值/虚值。取不到就退化成"只报行权价"，
    # 不拿某个合约的价格冒充标的价。
    from . import sources
    spot = None
    try:
        spot = sources.fetch_quote(code, _market(code)).get("price")
    except Exception:  # noqa: BLE001 —— 报价失败不该让整张期权表消失
        spot = None

    call_oi = sum(c["open_interest"] or 0 for c in calls)
    put_oi = sum(p["open_interest"] or 0 for p in puts)
    call_vol = sum(c["volume"] or 0 for c in calls)
    put_vol = sum(p["volume"] or 0 for p in puts)

    atm = None
    if spot:
        atm = min((r["strike"] for r in chain), key=lambda k: abs(k - spot))

    # 每个合约标出实值/虚值（认购：行权价 < 现价 = 实值；认沽相反）
    if spot:
        for r in chain:
            c, p = r.get("call"), r.get("put")
            if c:
                c["moneyness"] = "itm" if c["strike"] < spot else "otm" if c["strike"] > spot else "atm"
            if p:
                p["moneyness"] = "itm" if p["strike"] > spot else "otm" if p["strike"] < spot else "atm"

    front = _front_month(months)
    front_chain = [r for r in chain if r["month"] == front] if front else chain

    res = {
        "underlying": code,
        "underlying_name": UNDERLYINGS[code],
        "spot": spot,
        "chain": chain,
        "months": months,
        "front_month": front,
        "stats": {
            "call_oi": call_oi, "put_oi": put_oi,
            "call_volume": call_vol, "put_volume": put_vol,
            "pcr_oi": round(put_oi / call_oi, 4) if call_oi else None,
            "pcr_volume": round(put_vol / call_vol, 4) if call_vol else None,
            "atm_strike": atm,
            "max_pain": _max_pain(front_chain),
            "max_pain_month": front,
            "contracts": len(chain),
        },
        "source": "eastmoney_push2",
        "notes": [
            "PCR = 认沽持仓 ÷ 认购持仓；大于 1 说明看跌头寸更重",
            "最痛点位按持仓量算，是期权买方的总内在价值最小处，不是预测",
            "源方未提供隐含波动率与希腊字母（相关列为空），本平台不自行反解",
        ],
        "as_of": None,
    }
    resilience.cache_save(ck, res, "eastmoney_push2")
    return res
