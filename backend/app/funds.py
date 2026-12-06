"""基金：场外（净值）+ 场内（ETF/LOF）统一到一个模型。

**为什么必须统一**：用户不关心"这只 510300 在场内、那只 000001 在场外"，
他只想"看看我的基金赚了多少、回撤多大、要不要换"。如果两个入口两套指标，
组合里就拼不起来。所以这里的出口一律是同一个形状：
`{code, key, name, kind, nav: [...], metrics: {...}, period: {...}}`。

数据源（2026-12-06 全部实测）：
  - `pingzhongdata/{code}.js`：一次给全量（净值 6059 条、五维评分、经理、
    资产配置、规模、持有人结构、股票仓位、持仓代码）。**首选**。
  - `f10/lsjz`：场外净值历史，但 **pageSize 硬上限 20**（实测 40/50/100
    都只回 20 条）。所以要长历史只能靠 pingzhongdata，这个接口只用来取
    最近 20 天的申购赎回状态。
  - `data/rankhandler.aspx`：基金排行，服务端排序 + 阶段涨幅齐全。
  - 场内 ETF/LOF 的行情走 `sources.fetch_kline_daily`（东财→腾讯→新浪）。

铁律：净值/价格缺失就是 None，绝不补 0；阶段收益历史不够长返回 None，
不退化成"有多少算多少"（那会把成立 2 个月的基金算出漂亮的"近 3 年"）。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from .db import data_dir
from . import analytics as ana
from . import indicators as ind
from . import sources
from .sources import KIND_ETF, KIND_FUND_OTC, KIND_LOF, MARKET_OTC, SourceError


# --------------------------------------------------------------- JS 取值

def extract_js_value(js: str, name: str) -> Any:
    """从 `var NAME = <value>;` 里取出 value 并 json 化。

    为什么不能直接正则：pingzhongdata 是**上百 KB 的 JS**，值里含大量
    括号、转义、`\\u003cbr\\u003e`，贪婪匹配会跨过多个变量。
    这里做的是真正的括号配对扫描，遇到字符串内的括号跳过。

    取不到就返回 None —— 调用方据此标"该字段源未提供"，而不是崩掉整页。
    """
    m = re.search(rf"var\s+{re.escape(name)}\s*=\s*", js)
    if not m:
        return None
    i = m.end()
    n = len(js)
    if i >= n:
        return None
    ch = js[i]
    if ch in "[{":
        open_ch, close_ch = ("[", "]") if ch == "[" else ("{", "}")
        depth = 0
        in_str = False
        esc = False
        j = i
        while j < n:
            c = js[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                j += 1
                continue
            if c == '"':
                in_str = True
            elif c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    raw = js[i:j + 1]
                    try:
                        return json.loads(raw)
                    except json.JSONDecodeError:
                        # 前端 JS 常见单引号/尾逗号，不硬猜，交给调用方当缺失
                        return None
            j += 1
        return None
    if ch in "\"'":
        end = js.find(ch, i + 1)
        return js[i + 1:end] if end > 0 else None
    end = js.find(";", i)
    if end < 0:
        return None
    raw = js[i:end].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


# --------------------------------------------------------------- 数据源

def fetch_profile_raw(code: str) -> str:
    """拉 pingzhongdata 原始 JS。

    这个域名不走 `_get_json`（返回 text/javascript，不是 JSON），
    但**必须是同一个出网口** `_http_get`，否则测试 patch 会漏。
    """
    url = f"https://fund.eastmoney.com/pingzhongdata/{code}.js"
    r = sources._http_get(url, {"v": "20261206"}, timeout=20)
    if r.status_code != 200:
        raise SourceError("eastmoney_fund", f"HTTP {r.status_code}")
    txt = r.text
    if "var fS_name" not in txt:
        # 被拦或基金不存在 —— 两种情况都不能当"空数据"
        raise SourceError("eastmoney_fund", "响应中无基金信息（基金不存在或被拦截）")
    return txt


def fetch_otc_nav_recent(code: str, page: int = 1) -> dict:
    """场外基金最近净值（含申购赎回状态）。**pageSize 上限 20**，别指望拿长历史。"""
    data = sources._get_json(
        "https://api.fund.eastmoney.com/f10/lsjz",
        {"fundCode": code, "pageIndex": str(page), "pageSize": "20"},
        "eastmoney_fund",
    )
    payload = data.get("Data") or {}
    rows = payload.get("LSJZList") or []
    out = []
    for r in rows:
        out.append({
            "date": r.get("FSRQ"),
            "nav": _f(r.get("DWJZ")),
            "acc_nav": _f(r.get("LJJZ")),
            "ret": _f(r.get("JZZZL")) / 100 if _f(r.get("JZZZL")) is not None else None,
            "purchase": r.get("SGZT"),
            "redeem": r.get("SHZT"),
        })
    return {"rows": out, "total": data.get("TotalCount")}


def _f(v: Any) -> float | None:
    if v in (None, "", "--", "-"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_rank(fund_type: str = "all", sort: str = "1nzf", order: str = "desc",
               page: int = 1, size: int = 50) -> list[dict]:
    """基金排行。`ft` 取值：all / gp(股票型) / hh(混合型) / zq(债券型) /
    zs(指数型) / qdii / lof / etf ...

    东财 `rankData.datas` 是**逗号分隔字符串**，不是 JSON 对象，字段按位置取。
    实测原始行（24 个字段，刻意抄在这里，改索引前先对一遍 —— 已经错过一次）：
    ```
    002910,易方达供给改革混合A,YFDGJGGHHA,2026-12-04,6.8931,6.8931,
    -2.75,-3.51,-8.24,-16.79,16.03,100.25,175.76,160.67,87.06,589.31,
    2017-01-25,1,95.9882,1.50%,0.15%,1,0.15%,1,178.64
    ```
     0 代码  1 名称  2 拼音  3 日期  4 单位净值  5 累计净值
     6 日  7 近1周  8 近1月  9 近3月  10 近6月  11 近1年
     12 近2年  13 近3年  14 今年来  15 成立来  16 成立日
     17 自定义  18 自定义(评分)  19 原费率  20 现费率
     21 自定义  22 自定义  23 自定义  24 规模(亿)
    费率带 `%`，必须清洗 —— 直接 float("1.50%") 会静默变 None，
    界面上就成了一片"—"，看起来像源没给。
    """
    txt = _fetch_rank_text(fund_type, sort, order, page, size)
    m = re.search(r"datas:\s*\[(.*?)\]\s*,\s*allRecords", txt, re.S)
    if not m:
        m = re.search(r"datas:\s*\[(.*?)\]", txt, re.S)
    # 🔴 找不到 datas 或行集为空 ⇒ **报错，不返回空列表**。
    # 返回 [] 会让界面显示"没有符合条件的基金"，而真相是源被拦/挂了 ——
    # "没有"和"没取到"是两种完全不同的结论，混同就是撒谎（铁律：失败不伪装空集合）。
    if not m:
        raise SourceError("eastmoney_fund", "排行报文里没有 datas（疑似拦截页）")
    body = m.group(1)
    if not body.strip():
        raise SourceError("eastmoney_fund", "排行返回空行集（源异常或该分类无数据）")
    items = re.findall(r'"([^"]*)"', body)
    out = []
    for it in items:
        p = it.split(",")
        if len(p) < 17:
            continue
        g = lambda i: _f(p[i]) if len(p) > i else None
        out.append({
            "code": p[0], "name": p[1], "date": p[3],
            "nav": g(4), "acc_nav": g(5),
            "ret_1d": _pct(g(6)), "ret_1w": _pct(g(7)), "ret_1m": _pct(g(8)),
            "ret_3m": _pct(g(9)), "ret_6m": _pct(g(10)), "ret_1y": _pct(g(11)),
            "ret_2y": _pct(g(12)), "ret_3y": _pct(g(13)),
            "ret_ytd": _pct(g(14)), "ret_since": _pct(g(15)),
            "established": (p[16] or None) if len(p) > 16 else None,
            "score": _f(p[18]) if len(p) > 18 else None,
            "fee_original": _pct(_f((p[19] or "").replace("%", "")))if len(p) > 19 else None,
            "fee_current": _pct(_f((p[20] or "").replace("%", ""))) if len(p) > 20 else None,
            "scale": g(24) if len(p) > 24 else None,
            "kind": KIND_FUND_OTC, "market": MARKET_OTC,
        })
    return out


def _pct(v: float | None) -> float | None:
    """东财涨跌幅是百分数（6.72 = +6.72%）→ 存成小数。缺失保持 None。

    统一存小数是硬口径：组合、归因、相关性全用小数，
    某一层用百分数就会出现"收益 672%"这种 100 倍错误。
    """
    return None if v is None else v / 100


def _fetch_rank_text(fund_type: str, sort: str, order: str, page: int, size: int) -> str:
    params = {
        "op": "ph", "dt": "kf", "ft": fund_type, "rs": "", "gs": "0",
        "sc": sort, "st": order, "sd": "", "ed": "", "qdii": "",
        "tabSubtype": ",,,,,", "pi": str(page), "pn": str(size), "dx": "1",
    }
    r = sources._http_get(
        "https://fund.eastmoney.com/data/rankhandler.aspx",
        params, timeout=20,
        headers={"Referer": "https://fund.eastmoney.com/data/fundranking.html"},
    )
    if r.status_code != 200:
        raise SourceError("eastmoney_fund", f"HTTP {r.status_code}")
    if "rankData" not in r.text:
        raise SourceError("eastmoney_fund", "响应无排行数据（疑似拦截）")
    return r.text


# --------------------------------------------------------------- 组装

def _nav_points(trend: list) -> list[dict]:
    """netWorthTrend → [{date, nav, adj, ret}]，`adj` 是**复权净值**。

    🔴 为什么必须有 adj（血证 2026-12-06）：
    源方 `y` 是**单位净值**，它把历次分红扣掉了 —— 华夏成长 2001 年至今
    单位净值 1.0 → 1.03，看起来 25 年只涨 3%；而累计净值 3.60（+260%）、
    按 `equityReturn` 累乘的复权净值 6.71（**+571%**）。
    用单位净值算长期收益，会把一只 25 年 6.7 倍的基金显示成"垃圾"，
    直接误导卖出决策。行业标准口径是"分红再投资"，即复权净值。
    `equityReturn` 是源方给的日回报（已剔除分红影响），累乘即得复权序列。
    """
    from datetime import datetime, timezone, timedelta

    out = []
    adj = 1.0
    for i, p in enumerate(trend or []):
        x = p.get("x")
        if x is None:
            continue
        d = datetime.fromtimestamp(x / 1000, tz=timezone.utc)
        r = p.get("equityReturn")
        ret = None if r is None else _f(r) / 100
        # 第一根作基准 1.0；之后按日回报累乘
        if i > 0 and ret is not None:
            adj *= (1 + ret)
        out.append({
            "date": (d + timedelta(hours=8)).strftime("%Y-%m-%d"),
            "nav": _f(p.get("y")),
            "adj": round(adj, 6),
            "ret": ret,
            "dividend": p.get("unitMoney") or None,
        })
    out.sort(key=lambda r: r["date"])
    return out


def metrics_from_nav(points: list[dict]) -> dict:
    """从净值点算全套风险收益指标（与组合评估共用 analytics）。

    **一律用复权净值 adj**（见 `_nav_points` 的说明）。若该点没有 adj
    （老调用方/场内数据），退回 nav —— 但调用方要知道口径已经不同。
    """
    levels = [p.get("adj") if p.get("adj") is not None else p["nav"] for p in points]
    rets = ana.returns_from_levels(levels)
    n = sum(1 for v in levels if v is not None)
    dates = [p["date"] for p in points]
    return {
        "annual_return": ind.annualized_return(levels, n),
        "max_drawdown": ind.max_drawdown(levels),
        "volatility": ind.volatility(rets),
        "sharpe": ind.sharpe(rets, 0.02),
        "sortino": ana.sortino(rets),
        "calmar": ana.calmar(levels, n),
        "win_rate": ana.win_rate(rets),
        "period": ana.period_returns(dates, levels),
        "samples": n,
        "basis": "adj",       # 口径显式回传，界面要标
    }


_SIZE_RE = re.compile(r"([\d.]+)\s*(亿|万)")
_COUNT_RE = re.compile(r"(\d+)\s*只")


def _manager_size(raw: object) -> tuple[float | None, int | None, str | None]:
    """把 `"399.10亿(23只基金)"` 拆成 (399.10, 23, 原文)。

    源里规模是**带单位、带只数**的一句话，不是数字。直接透传给前端
    会让"数值格式化"拿到字符串 → 运行时抛错 → 整个页面白掉（实测）。
    解析不出来就回 null，不猜 0：规模的单位是"亿"，猜错量级比不显示更糟。
    """
    if not isinstance(raw, str) or not raw.strip():
        return None, None, None
    text = raw.strip()
    m = _SIZE_RE.search(text)
    size = None
    if m:
        try:
            size = float(m.group(1))
            if m.group(2) == "万":
                size /= 10000.0
        except ValueError:
            size = None
    c = _COUNT_RE.search(text)
    count = int(c.group(1)) if c else None
    return size, count, text


def otc_detail(code: str) -> dict:
    """场外基金详情。一次 pingzhongdata 拿全，避免多次往返。"""
    cached = _cache_get(f"of{code}")
    if cached is not None:
        return cached
    js = fetch_profile_raw(code)
    name = extract_js_value(js, "fS_name")
    trend = extract_js_value(js, "Data_netWorthTrend") or []
    points = _nav_points(trend)
    if not points:
        raise SourceError("eastmoney_fund", "净值曲线为空")

    evalu = extract_js_value(js, "Data_performanceEvaluation") or {}
    managers_raw = extract_js_value(js, "Data_currentFundManager") or []
    alloc = extract_js_value(js, "Data_assetAllocation") or {}
    scale = extract_js_value(js, "Data_fluctuationScale") or {}
    holder = extract_js_value(js, "Data_holderStructure") or {}
    positions = extract_js_value(js, "Data_fundSharesPositions") or []
    codes_new = extract_js_value(js, "stockCodesNew") or []

    managers = []
    for m in managers_raw if isinstance(managers_raw, list) else []:
        power = m.get("power") or {}
        profit = m.get("profit") or {}
        series = (profit.get("series") or [{}])[0].get("data") or []
        size, count, size_text = _manager_size(m.get("fundSize"))
        managers.append({
            "name": m.get("name"), "star": m.get("star"),
            "work_time": m.get("workTime"),
            "fund_size": size,          # 亿元；解析不出就是 null，不补 0
            "fund_count": count,        # 在管只数
            "fund_size_text": size_text,  # 源原文，界面兜底用
            "score": _f(power.get("avr")),
            "score_items": [{"name": c, "score": s}
                            for c, s in zip(power.get("categories") or [],
                                            power.get("data") or [])],
            # 任期收益 vs 同类 vs 沪深300 —— 单看收益没有意义，必须给对照
            "tenure_vs": [{"name": c, "ret": _f(d.get("y")) / 100 if _f(d.get("y")) is not None else None}
                          for c, d in zip(profit.get("categories") or [], series)],
        })

    def _series(name: str) -> list:
        for s in (alloc.get("series") or []):
            if s.get("name") == name:
                return s.get("data") or []
        return []

    cats = alloc.get("categories") or []
    asset = {
        "categories": cats,
        "stock": _series("股票占净比"),
        "bond": _series("债券占净比"),
        "cash": _series("现金占净比"),
        "net_assets": _series("净资产"),
    }

    # 股票仓位：[[ts, pct], ...]，取最近 60 个观察点（季报+估算混杂，源方口径）
    pos = []
    for row in positions[-60:] if isinstance(positions, list) else []:
        if isinstance(row, list) and len(row) >= 2:
            from datetime import datetime, timezone, timedelta
            d = datetime.fromtimestamp(row[0] / 1000, tz=timezone.utc) + timedelta(hours=8)
            pos.append({"date": d.strftime("%Y-%m-%d"), "ratio": _f(row[1]) / 100
                        if _f(row[1]) is not None else None})

    holdings = []
    for c in codes_new if isinstance(codes_new, list) else []:
        if isinstance(c, str) and "." in c:
            mkt, cd = c.split(".", 1)
            holdings.append({"code": cd,
                             "market": "sh" if mkt == "1" else "sz",
                             "key": ("sh" if mkt == "1" else "sz") + cd})

    hcats = holder.get("categories") or []
    hseries = {s.get("name"): s.get("data") for s in (holder.get("series") or [])}

    # 持仓权重需要单独走 F10 档案接口；取不到不影响其余字段
    try:
        hold = holdings_detail(code)
    except SourceError:
        hold = {"report_date": None, "stocks": [], "coverage": None, "bonds": []}

    result = {
        "code": code, "key": f"{MARKET_OTC}{code}", "name": name,
        "kind": KIND_FUND_OTC, "market": MARKET_OTC,
        "nav": {"points": points[-1200:], "total": len(points),
                "latest": points[-1]["nav"], "latest_date": points[-1]["date"]},
        "metrics": metrics_from_nav(points),
        "evaluation": {
            "avg": _f(evalu.get("avr")),
            "items": [{"name": c, "score": s, "desc": d}
                      for c, s, d in zip(evalu.get("categories") or [],
                                         evalu.get("data") or [],
                                         evalu.get("dsc") or [])],
        },
        "managers": managers,
        "asset_allocation": asset,
        "scale": {"categories": scale.get("categories") or [],
                  "values": [s.get("y") for s in (scale.get("series") or [])],
                  "mom": [s.get("mom") for s in (scale.get("series") or [])]},
        "holder": {"categories": hcats,
                   "institution": hseries.get("机构持有比例") or [],
                   "individual": hseries.get("个人持有比例") or [],
                   "internal": hseries.get("内部持有比例") or []},
        "stock_position": pos,
        "holdings": holdings,
        "holdings_detail": hold,
        "peer": _peer_rank(js),
        "grand_total": _grand_total(js),
        "buy_sell": _buy_sell(js),
        "bond_codes": _bond_codes(js),
        "dividends": _dividends(points),
        "fees": {
            "source_rate": _f(extract_js_value(js, "fund_sourceRate")),
            "current_rate": _f(extract_js_value(js, "fund_Rate")),
            "min_purchase": _f(extract_js_value(js, "fund_minsg")),
        },
        "source": "eastmoney_fund",
        # 源方给的阶段涨幅（口径与本地计算略有差异，单独标注不混用）
        "source_period": {
            "1m": _pct(_f(extract_js_value(js, "syl_1y"))),
            "3m": _pct(_f(extract_js_value(js, "syl_3y"))),
            "6m": _pct(_f(extract_js_value(js, "syl_6y"))),
            "1y": _pct(_f(extract_js_value(js, "syl_1n"))),
        },
    }
    return _cache_put(f"of{code}", result)


def exchange_detail(code: str, market: str) -> dict:
    """场内 ETF/LOF 详情：用日K + 同一套指标，形状向场外看齐。"""
    ck = f"{market}{code}"
    cached = _cache_get(ck)
    if cached is not None:
        return cached
    rows, src = sources.fetch_kline_daily(code, market, limit=1000)
    points = [{"date": r.date, "nav": r.close, "ret": None, "dividend": None}
              for r in rows if r.close is not None]
    if not points:
        raise SourceError("all", "场内基金日K为空")
    # 日收益用收盘价补算（场外源直接给 equityReturn，场内要自己算）
    rets = ana.returns_from_levels([p["nav"] for p in points])
    for p, r in zip(points, rets):
        p["ret"] = r
    quote = None
    try:
        quote = sources.fetch_quote(code, market)
    except SourceError:
        quote = None
    return _cache_put(ck, {
        "code": code, "key": ck,
        "name": (quote or {}).get("name"),
        "kind": sources.classify_kind(code, market), "market": market,
        "nav": {"points": points[-1200:], "total": len(points),
                "latest": points[-1]["nav"], "latest_date": points[-1]["date"]},
        "metrics": metrics_from_nav(points),
        "quote": quote,
        "source": src,
    })


def fund_detail(key: str) -> dict:
    """统一入口：`of000001` 走场外，`sh510300` 走场内。"""
    inst = sources.parse_instrument(key)
    if inst.kind == KIND_FUND_OTC:
        d = otc_detail(inst.code)
    elif inst.kind in (KIND_ETF, KIND_LOF):
        d = exchange_detail(inst.code, inst.market)
    else:
        raise ValueError(f"{key} 不是基金（类别 {inst.kind}）")
    # 补名称兜底：场内有源不给名称的情况
    if not d.get("name"):
        d["name"] = inst.key
    return d


# --------------------------------------------------------------- 全量名录（统一搜索）

#: `[["000001","HXCZHH","华夏成长混合","混合型-灵活","HUAXIA..."], …]`
#: 3.5MB / 2 万+ 只。**进程内缓存一天**（落盘一份，冷启动不必再拉）。
_FUND_LIST: list[tuple[str, str, str, str]] | None = None
_FUND_LIST_AT = 0.0
_FUND_LIST_TTL = 86400


def fund_list() -> list[tuple[str, str, str, str]]:
    """全量基金名录 `(code, 拼音缩写, 名称, 类型)`。

    为什么需要：搜索框里输入"消费"或"创新药"，用户想找的是**基金**，
    而 A 股快照里根本没有这些名字。没有这份名录，"统一搜索"就只能是
    "股票搜索"。
    """
    global _FUND_LIST, _FUND_LIST_AT
    now = time.time()
    if _FUND_LIST is not None and now - _FUND_LIST_AT < _FUND_LIST_TTL:
        return _FUND_LIST
    # 先试磁盘缓存：3.5MB 拉一次要好几秒，冷启动不该每次都等
    try:
        raw = (data_dir() / "fund_list.json").read_text(encoding="utf-8")
        cached = json.loads(raw)
        if now - float(cached.get("at") or 0) < _FUND_LIST_TTL and cached.get("rows"):
            _FUND_LIST = [tuple(r) for r in cached["rows"]]
            _FUND_LIST_AT = float(cached.get("at") or 0)
            return _FUND_LIST
    except (OSError, ValueError, TypeError):
        pass
    r = sources._http_get("https://fund.eastmoney.com/js/fundcode_search.js",
                          {"v": "20261206"}, timeout=25)
    if r.status_code != 200:
        raise SourceError("eastmoney_fund", f"基金名录 HTTP {r.status_code}")
    txt = r.text.lstrip("\ufeff")
    i, j = txt.find("["), txt.rfind("]")
    if i < 0 or j <= i:
        raise SourceError("eastmoney_fund", "基金名录报文结构不符")
    data = json.loads(txt[i:j + 1])
    rows = [tuple(x[:4]) for x in data if isinstance(x, list) and len(x) >= 4]
    if len(rows) < 1000:
        # 名录不可能只有几百只 —— 太少说明被截断，宁可报错也不给半份名录
        raise SourceError("eastmoney_fund", f"基金名录行数异常（{len(rows)} 行）")
    _FUND_LIST, _FUND_LIST_AT = rows, now
    try:
        (data_dir() / "fund_list.json").write_text(
            json.dumps({"at": now, "rows": rows}, ensure_ascii=False),
            encoding="utf-8")
    except OSError:
        pass      # 写不了缓存不影响本次使用
    return rows


def instrument_of_fund(code: str) -> tuple[str, str]:
    """名录里的一只基金 → `(market, kind)`。

    名录（fundcode_search）把场内 ETF/LOF 也列在里面（例如 159622 创新药ETF），
    如果一律当"场外 of 前缀"，用户点进去会走 `pingzhongdata` 而拿不到净值。
    所以这里先按代码段判场内，剩下的才算场外。

    代码段规则**只写在 `sources.market_of_fund_code` 一处** —— 上一轮这里
    自己抄了一份，两处规则一旦分叉，就是"搜索结果说场内、自选池说场外"这种
    最难查的错。宁可多绕一层，也不要两个真相。
    """
    c = (code or "").strip()
    mk = sources.market_of_fund_code(c)
    if mk:
        return mk, sources.classify_kind(c, mk)
    return MARKET_OTC, KIND_FUND_OTC


def search_funds(q: str, limit: int = 20) -> list[dict]:
    """在基金名录里按 代码 / 名称 / 拼音缩写 搜。

    排序：代码前缀 > 名称前缀 > 拼音前缀 > 包含。同分按代码升序，
    保证同样的查询每次结果顺序一致（否则用户会觉得"搜出来的东西在乱跳"）。
    """
    t = (q or "").strip().upper()
    if not t:
        return []
    rows = fund_list()
    hits: list[tuple[int, str, dict]] = []
    for code, abbr, name, ftype in rows:
        n = (name or "").upper()
        rank = None
        if code == t:
            rank = 0
        elif code.startswith(t):
            rank = 1
        elif n.startswith(t):
            rank = 2
        elif (abbr or "").upper().startswith(t):
            rank = 3
        elif t in n or t in (abbr or "").upper():
            rank = 4
        if rank is None:
            continue
        market, kind = instrument_of_fund(code)
        hits.append((rank, code, {"code": code, "name": name, "type": ftype,
                                  "abbr": abbr, "kind": kind, "market": market,
                                  "key": f"{market}{code}",
                                  "on_exchange": market != MARKET_OTC}))
    hits.sort(key=lambda x: (x[0], x[1]))
    return [h[2] for h in hits[:limit]]


# --------------------------------------------------------------- 详情缓存
#: 详情一次要拉 ~770KB 的 pingzhongdata，对比 5 只就是 3.8MB。
#: 5 分钟缓存足以覆盖"来回切换视图"，又不至于让净值陈旧到误导。
_DETAIL_TTL = 300.0
_DETAIL_CACHE: dict[str, tuple[float, dict]] = {}

#: F10 档案类（持仓 / 行业配置 / 费率表）的缓存。按季报更新，30 分钟不影响
#: 新鲜度，但能把同一只基金的重复请求压到 1 次 —— 东财对连续请求会回 514。
_F10_TTL = 1800.0
_F10_CACHE: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    _DETAIL_CACHE.clear()
    _RANK_CACHE.clear()
    _F10_CACHE.clear()


def _cache_get(k: str) -> dict | None:
    hit = _DETAIL_CACHE.get(k)
    if hit and time.time() - hit[0] < _DETAIL_TTL:
        return hit[1]
    return None


def _cache_put(k: str, v: dict) -> dict:
    _DETAIL_CACHE[k] = (time.time(), v)
    return v


# --------------------------------------------------------------- 同类排名 / 业绩对比


def _ts_date(x: Any) -> str | None:
    from datetime import datetime, timedelta, timezone

    if x in (None, ""):
        return None
    try:
        return (datetime.fromtimestamp(float(x) / 1000, tz=timezone.utc)
                + timedelta(hours=8)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return None


def _peer_rank(js: str) -> dict:
    """同类排名：`Data_rateInSimilarType` = [{x, y=名次, sc=总数}]。

    源方另一条 `Data_rateInSimilarPersent` 是"战胜同类的百分比"，
    与 y/sc 互为补数（实测 y/sc=49/163 → 69.94%）。这里统一用名次，
    因为"第 49 / 163"比"69.9 百分位"更不容易被读反。
    """
    raw = extract_js_value(js, "Data_rateInSimilarType") or []
    pts = []
    for it in raw if isinstance(raw, list) else []:
        d = _ts_date(it.get("x"))
        y, sc = it.get("y"), it.get("sc")
        if d and y is not None and sc:
            pts.append({"date": d, "rank": int(y), "total": int(sc)})
    if not pts:
        return {}
    pts.sort(key=lambda p: p["date"])
    last = pts[-1]
    return {
        "rank": last["rank"], "total": last["total"],
        "percentile": round(1 - last["rank"] / last["total"], 4) if last["total"] else None,
        "date": last["date"],
        "series": pts[-500:],
    }


def _grand_total(js: str) -> list[dict]:
    """业绩对比：本基金 / 同类平均 / 沪深300 的累计收益曲线（%）。"""
    raw = extract_js_value(js, "Data_grandTotal") or []
    out = []
    for item in raw if isinstance(raw, list) else []:
        pts = []
        for row in item.get("data") or []:
            if isinstance(row, list) and len(row) >= 2:
                d = _ts_date(row[0])
                if d and row[1] is not None:
                    pts.append({"date": d, "value": round(float(row[1]) / 100, 6)})
        if pts:
            pts.sort(key=lambda p: p["date"])
            out.append({"name": item.get("name") or "", "points": pts})
    return out


def _buy_sell(js: str) -> dict:
    """申购赎回：季度份额变动。`期间申购`/`期间赎回`/`总份额`，单位亿份。"""
    raw = extract_js_value(js, "Data_buySedemption") or {}
    cats = raw.get("categories") or []
    series = {s.get("name"): s.get("data") for s in (raw.get("series") or [])}
    return {"categories": cats,
            "purchase": series.get("期间申购") or [],
            "redeem": series.get("期间赎回") or [],
            "shares": series.get("总份额") or []}


def _bond_codes(js: str) -> list[dict]:
    raw = extract_js_value(js, "zqCodesNew")
    out = []
    if isinstance(raw, str):
        for part in raw.split(","):
            p = part.strip().split(".")
            if len(p) == 2:
                out.append({"code": p[1], "market": "sh" if p[0] == "1" else "sz"})
    return out


def _dividends(points: list[dict]) -> list[dict]:
    """分红记录。

    源方 `unitMoney` 只给「分红：每10份派现金元」，**金额是空的**（付费字段）。
    这里用净值缺口反推每份派现：
        分红 = 前一日单位净值 × (1 + 当日复权回报) − 当日单位净值
    复权回报（`equityReturn`）含分红再投，两条序列的差就是被分掉的部分。
    实测华夏成长 25 次分红反推出 0.030 / 0.050 / 0.100 / 0.500 这类整齐金额，
    与公开的分红公告一致，说明口径成立。
    反推值超过前一日净值 30% 的，是**份额折算**（如 2007-01-11 由 1.834 折到 0.979），
    不是分红，单独标出来 —— 当成分红会算出 83% 的"股息率"。
    """
    out = []
    for i in range(1, len(points)):
        p, prev = points[i], points[i - 1]
        if not p.get("dividend"):
            continue
        nav_p, nav_prev = p.get("nav"), prev.get("nav")
        ret = p.get("ret")
        if nav_p is None or not nav_prev or ret is None:
            continue
        div = nav_prev * (1 + ret) - nav_p
        if abs(div) < 0.002:
            continue
        ratio = div / nav_prev
        out.append({
            "date": p["date"],
            "per_share": round(div, 4),
            "kind": "split" if ratio > 0.3 else "cash",
            "ratio": round(ratio, 4),
        })
    return out[-40:]


# --------------------------------------------------------------- 持仓明细（含权重）


_JJCC_ROW = re.compile(
    r"<tr><td>(\d+)</td><td><a[^>]*>(\d{6})</a></td><td class='tol'><a[^>]*>([^<]+)</a>"
    r".*?<td class='tor'>([\d.]+)%</td><td class='tor'>([\d,.\-]+)</td>"
    r"<td class='tor'>([\d,.\-]+)</td>",
    re.S,
)
_REPORT_DATE = re.compile(r"截止至：<font[^>]*>(\d{4}-\d{2}-\d{2})</font>")

#: 境外持仓（QDII）是**另一套表格**：代码不是 6 位数字，而是 ISIN/当地代码
#: （越南基金实测是 `VN000000VIC9`），单元格是 `<td class='toc'><span>` 而不是
#: `<a>`。不认这套格式，QDII 基金的持仓面板会整块空白 —— 而它明明有数据。
_JJCC_TOC_ROW = re.compile(
    r"<tr><td>(\d+)</td><td class='toc'><span[^>]*>([^<]+)</span></td>"
    r"<td[^>]*><span>([^<]+)</span></td>"
    r".*?<td class='toc'>([\d.]+)%</td><td class='toc'>([\d,.\-]+)</td>"
    r"<td class='toc'>([\d,.\-]+)</td></tr>",
    re.S,
)


def _num_cn(s: str) -> float | None:
    t = (s or "").replace(",", "").strip()
    if t in ("", "-", "--"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _f10_html(kind: str, code: str, extra: str = "") -> str:
    """天天基金 F10 档案接口。返回的是 `var apidata={content:"<html>"}`，不是 JSON。

    带缓存（30 分钟）。原因不是省流量，是**限流**：一次详情页会同时要
    `jjcc`（持仓）和 `zqcc`（债券），再加上「盘中测算」又要一次持仓，
    连续请求同一个端点会被东财回 **HTTP 514**（2026-12-06 实测），
    表现为某一块数据忽然整块消失。缓存放在这一层，
    测试 monkeypatch 掉本函数时缓存自然不参与。
    """
    ck = f"f10:{kind}:{code}:{extra}"
    hit = _F10_CACHE.get(ck)
    if hit and time.time() - hit[0] < _F10_TTL:
        return hit[1]
    r = sources._http_get(
        "https://fundf10.eastmoney.com/FundArchivesDatas.aspx",
        {"type": kind, "code": code, **({"topline": "10"} if kind == "jjcc" else {}),
         "year": "", "month": ""},
        timeout=20,
        headers={"Referer": f"https://fundf10.eastmoney.com/{extra or f'ccmx_{code}.html'}"},
    )
    if r.status_code != 200:
        raise SourceError("eastmoney_f10", f"HTTP {r.status_code}")
    text = r.text
    if "apidata" not in text:
        raise SourceError("eastmoney_f10", "响应无 apidata（疑似拦截）")
    _F10_CACHE[ck] = (time.time(), text)
    return text


def holdings_detail(code: str) -> dict:
    """前十大重仓股（含占净值比例）+ 债券持仓。

    为什么必须补权重：`pingzhongdata` 只给持仓**代码**，不给比例 ——
    界面只能显示一排名字，"重仓"和"试仓"看起来一模一样。

    `a_share` 标记某一行是不是 A 股：QDII 的持仓是境外标的，行情源取不到
    报价、也不能点进 A 股详情页。界面据此决定「能不能点」，
    `intraday_estimate` 据此决定「算不算覆盖」，都靠这一个字段。
    """
    text = _f10_html("jjcc", code)
    rows = []
    for m in _JJCC_ROW.finditer(text):
        rank = int(m.group(1))
        # 接口一次会返回最近几个季度的明细，每个季度都从「序号 1」重新开始。
        # 不截断就会把三个季度拼成 30 行，覆盖率算成 110%，看起来像持仓泄漏。
        if rows and rank <= rows[-1]["rank"]:
            break
        rows.append({
            "rank": rank, "code": m.group(2), "name": m.group(3),
            "weight": round(float(m.group(4)) / 100, 6),
            "shares": _num_cn(m.group(5)), "value": _num_cn(m.group(6)),
            "a_share": True,
        })
    if not rows:
        # A 股表格一行都没匹配上时才走境外口径 —— 反过来先试境外会把
        # 「A 股表格里恰好有 span」这种情况误判。
        for m in _JJCC_TOC_ROW.finditer(text):
            rank = int(m.group(1))
            if rows and rank <= rows[-1]["rank"]:
                break
            rows.append({
                "rank": rank, "code": m.group(2).strip(), "name": m.group(3),
                "weight": round(float(m.group(4)) / 100, 6),
                "shares": _num_cn(m.group(5)), "value": _num_cn(m.group(6)),
                "a_share": False,
            })
    dm = _REPORT_DATE.search(text)
    bonds = []
    try:
        ztext = _f10_html("zqcc", code, f"zqcc_{code}.html")
        # 债券行的代码是裸 `<td>019827</td>`（不像股票那样包 `<a>`）
        for m in re.finditer(
            r"<tr><td>(\d+)</td><td>(\d{6})</td><td class='tol'>([^<]+)</td>"
            r"<td class='tor'>([\d.]+)%</td>", ztext):
            if bonds and int(m.group(1)) <= bonds[-1]["rank"]:
                break
            bonds.append({"rank": int(m.group(1)), "code": m.group(2),
                          "name": m.group(3), "weight": round(float(m.group(4)) / 100, 6)})
    except SourceError:
        bonds = []
    # 债券明细没有 topline 参数，源方会把该季度全部持仓都给出来；上屏只取前 10。
    bonds = bonds[:10]
    return {
        "report_date": dm.group(1) if dm else None,
        "stocks": rows,
        "coverage": round(sum(r["weight"] for r in rows), 6) if rows else None,
        "bonds": bonds,
        "source": "eastmoney_f10",
    }


# --------------------------------------------------------------- 4433 筛选


#: 排行接口支持的排序键。注意 **字段位置固定**：按 5 年排序只会改变顺序，
#: 返回的 25 个字段里并没有"近5年收益"。所以名次来自**排序后的位置**，
#: 不是从数值算出来的 —— 这点不做错，4433 的 5 年那一档才成立。
_HORIZON = [("1nzf", "1y", 0.25), ("2nzf", "2y", 0.25), ("3nzf", "3y", 0.25),
            ("5nzf", "5y", 0.25), ("6yzf", "6m", 1 / 3), ("3yzf", "3m", 1 / 3)]

_RANK_CACHE: dict[str, tuple[float, dict]] = {}
_RANK_TTL = 600.0


def _rank_map(fund_type: str, sc: str) -> dict[str, int]:
    """某区间下的**完整**名次表（code → 名次），翻页取全。"""
    out: dict[str, int] = {}
    page, size = 1, 5000
    while True:
        rows = fetch_rank(fund_type, sc, "desc", page, size)
        if not rows:
            break
        for r in rows:
            out.setdefault(r["code"], len(out) + 1)
        if len(rows) < size:
            break
        page += 1
        if page > 4:
            break
    return out


def screen_4433(fund_type: str = "gp", limit: int = 60) -> dict:
    """4433 法则：近 1/2/3/5 年同类前 1/4，近 6/3 月前 1/3。

    名次是**同类基金内的名次**（同 `ft` 分类），不是全市场。跨类型比较无意义：
    债券型基金的"近一年前 1/4"和股票型的不是同一个池子。
    """
    key = f"{fund_type}:4433"
    hit = _RANK_CACHE.get(key)
    if hit and time.time() - hit[0] < _RANK_TTL:
        return hit[1]

    maps: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    for sc, label, _ in _HORIZON:
        m = _rank_map(fund_type, sc)
        if not m:
            raise SourceError("eastmoney_fund", f"{label} 名次表为空")
        maps[label] = m
        totals[label] = len(m)

    base = fetch_rank(fund_type, "1nzf", "desc", 1, 5000)
    by_code = {r["code"]: r for r in base}
    passed = []
    for code, r in by_code.items():
        ok = True
        detail = {}
        for sc, label, q in _HORIZON:
            rank = maps[label].get(code)
            total = totals[label]
            if rank is None or not total:
                ok = False
                break
            detail[label] = {"rank": rank, "total": total,
                             "pct": round(rank / total, 4),
                             "pass": rank / total <= q}
            if not detail[label]["pass"]:
                ok = False
        if ok:
            passed.append({**r, "ranks": detail})
    # 按近一年收益**降序**：筛选结果的第一行应当是最好的那只。
    # 不能写成 `x.get("ret_1y") or -9` —— 收益恰好为 0 是合法值，会被 `or`
    # 当成缺失去排到末尾；也不能漏 `reverse=True`，否则最差的排最前。
    passed.sort(key=lambda x: (x["ret_1y"] if x.get("ret_1y") is not None else -9.0),
                reverse=True)

    # 各档命中数：用来解释"为什么只剩这么少"，而不是让用户以为筛坏了
    funnel = {}
    for _, label, q in _HORIZON:
        total = max(totals[label], 1)
        funnel[label] = sum(
            1 for code in by_code
            if maps[label].get(code, 10 ** 9) / total <= q
        )
    out = {"rule": "4433", "fund_type": fund_type,
           "universe": len(by_code), "matched": len(passed),
           "rows": passed[:limit], "funnel": funnel,
           "note": "近1/2/3/5年同类前 1/4；近6/3月前 1/3"}
    _RANK_CACHE[key] = (time.time(), out)
    return out


# --------------------------------------------------------------- 多基金对比


def compare_funds(keys: list[str]) -> dict:
    """最多 5 只基金并排：归一净值 + 指标 + 同类排名。"""
    from . import analytics as _ana

    if not keys:
        raise SourceError("funds", "没有选择基金")
    if len(keys) > 5:
        raise SourceError("funds", "一次最多对比 5 只")
    items, errors = [], []
    raw: dict[str, list[tuple[str, float]]] = {}
    for k in keys:
        try:
            cached = _cache_get(k)
            d = cached if cached is not None else fund_detail(k)
        except SourceError as e:
            errors.append(f"{k}: {e}")
            continue
        pts = [(p["date"], p["adj"] if p.get("adj") is not None else p["nav"])
               for p in d["nav"]["points"]]
        pts = [(dt, v) for dt, v in pts if v]
        if len(pts) < 2:
            errors.append(f"{k}: 净值点不足")
            continue
        raw[k] = pts
        items.append({
            "key": k, "name": d.get("name"), "kind": d.get("kind"),
            "market": d.get("market"), "metrics": d.get("metrics"),
            "peer": d.get("peer"), "start": pts[0][0], "end": pts[-1][0],
        })

    # 统一到**共同交易日**：各基金成立日不同，不裁剪就会拿"我 10 年、你 1 年"
    # 两条曲线比"同期收益"，谁短谁的收益被摊薄。
    if items and len(raw) == len(items):
        common = set.intersection(*[set(dt for dt, _ in v) for v in raw.values()])
        days = sorted(common)
        if len(days) >= 2:
            for it in items:
                m = dict(raw[it["key"]])
                vals = [m[dt] for dt in days]
                b = vals[0]
                rets = _ana.returns_from_levels(vals)
                it["nav"] = [{"date": dt, "value": round(v / b, 6)}
                             for dt, v in zip(days, vals)]
                it["window"] = {"start": days[0], "end": days[-1],
                                "return": round(vals[-1] / b - 1, 6),
                                "max_drawdown": ind.max_drawdown(vals),
                                "volatility": ind.volatility(rets),
                                "sharpe": ind.sharpe(rets, 0.02)}
        else:
            errors.append("所选基金的共同交易日不足 2 天，无法对齐")
    return {"items": items, "errors": errors,
            "window": ({"start": items[0]["window"]["start"],
                        "end": items[0]["window"]["end"]}
                       if items and items[0].get("window") else None)}


# --------------------------------------------------------------- 定投回测


def _xirr(flows: list[tuple[str, float]]) -> float | None:
    """内部收益率（年化）。二分法，不依赖 numpy。"""
    from datetime import datetime

    if len(flows) < 2:
        return None
    t0 = datetime.strptime(flows[0][0], "%Y-%m-%d")
    pts = [((datetime.strptime(d, "%Y-%m-%d") - t0).days / 365.0, v) for d, v in flows]
    if not any(v > 0 for _, v in pts) or not any(v < 0 for _, v in pts):
        return None

    def npv(r: float) -> float:
        return sum(v / (1 + r) ** t for t, v in pts)

    lo, hi = -0.9999, 10.0
    a, b = npv(lo), npv(hi)
    if a * b > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        m = npv(mid)
        if abs(m) < 1e-9:
            return mid
        if a * m <= 0:
            hi = mid
        else:
            lo, a = mid, m
    return (lo + hi) / 2


def dca_backtest(key: str, start: str, end: str, amount: float = 1000.0,
                 freq: str = "monthly", mode: str = "fixed",
                 take_profit: float | None = None,
                 add_on_drop: float | None = None,
                 add_amount: float | None = None) -> dict:
    """基金定投回测。

    口径：
    - 一律用**复权净值**（分红再投），否则分红会被当成亏损。
    - 买入价 = 当日净值（场外基金没有盘中价，不存在"收盘价成交"的歧义）。
    - 不做申赎费扣除 —— 费率随渠道/持有期变化，硬编码一个数字比不写更误导。
    - `take_profit` 触发时**全部赎回并转为现金**，之后不再买入（不自动重启）。
    - 年化用 IRR（资金加权），不是"总收益 / 年数" —— 定投是分批投入，
      简单年化会系统性高估。
    """
    d = fund_detail(key)
    pts = [p for p in d["nav"]["points"] if p["date"] >= start and p["date"] <= end]
    pts = [p for p in pts if (p.get("adj") if p.get("adj") is not None else p.get("nav"))]
    if len(pts) < 5:
        raise SourceError("funds", "区间内净值点不足 5 个")
    px = [(p["date"], p["adj"] if p.get("adj") is not None else p["nav"]) for p in pts]

    if freq == "monthly":
        buys = set()
        seen = set()
        for dt, _ in px:
            ym = dt[:7]
            if ym not in seen:
                seen.add(ym)
                buys.add(dt)
    elif freq == "weekly":
        buys = {dt for i, (dt, _) in enumerate(px) if i % 5 == 0}
    else:
        buys = {dt for dt, _ in px}

    shares = 0.0
    holding_cost = 0.0     # **当前持仓**的成本，止盈按它算，不是按历史总投入
    cash = 0.0             # 止盈后闲置的现金（不自动再投）
    invested = 0.0         # 累计投入（外部现金流）
    trades = 0
    last_buy_px = None
    records = []
    flows: list[tuple[str, float]] = []
    curve = []
    scheduled = 0

    for dt, p in px:
        if dt in buys:
            scheduled += 1
            buy = amount
            if mode == "value_avg":
                # 目标市值 = 期数 × 每期金额；差多少补多少（多则不再买）
                target = amount * scheduled
                buy = max(0.0, target - (shares * p + cash))
            if buy > 0:
                shares += buy / p
                holding_cost += buy
                invested += buy
                trades += 1
                last_buy_px = p
                flows.append((dt, -buy))
                records.append({"date": dt, "action": "buy", "price": round(p, 4),
                                "amount": round(buy, 2)})
        if add_on_drop and last_buy_px and p <= last_buy_px * (1 - add_on_drop):
            extra = add_amount or amount
            shares += extra / p
            holding_cost += extra
            invested += extra
            trades += 1
            last_buy_px = p
            flows.append((dt, -extra))
            records.append({"date": dt, "action": "add", "price": round(p, 4),
                            "amount": round(extra, 2)})
        # 止盈看**这一轮持仓**的收益率。若按"累计投入"算，卖出后现金还留在账上，
        # 下个月一买就又超过阈值，于是变成每月卖一次（实测 37 次，年化算出 44%）。
        if (take_profit and holding_cost > 0
                and shares * p / holding_cost - 1 >= take_profit):
            proceeds = shares * p
            cash += proceeds
            records.append({"date": dt, "action": "sell", "price": round(p, 4),
                            "amount": round(proceeds, 2),
                            "ret": round(shares * p / holding_cost - 1, 4)})
            shares = 0.0
            holding_cost = 0.0
        curve.append({"date": dt, "value": round(shares * p + cash, 2),
                      "cost": round(invested, 2)})

    last_px = px[-1][1]
    final_value = shares * last_px + cash
    flows.append((px[-1][0], final_value))
    pnl = final_value - invested
    irr = _xirr(flows)
    values = [c["value"] for c in curve]
    return {
        "key": key, "name": d.get("name"),
        "window": {"start": px[0][0], "end": px[-1][0], "points": len(px)},
        "params": {"amount": amount, "freq": freq, "mode": mode,
                   "take_profit": take_profit, "add_on_drop": add_on_drop,
                   "add_amount": add_amount},
        "invested": round(invested, 2),
        "value": round(final_value, 2),
        "pnl": round(pnl, 2),
        "pnl_pct": round(pnl / invested, 6) if invested else None,
        "irr": None if irr is None else round(irr, 6),
        "max_drawdown": ind.max_drawdown(values),
        "trades": trades,
        "records": records[-80:],
        "curve": curve[-900:],
        "basis": "adj",
    }


# --------------------------------------------------------------- 行业配置（穿透）
#
# 端点：`api.fund.eastmoney.com/f10/HYPZ`（不是 `FundArchivesDatas.aspx?type=hytz`）
# —— 后者实测只回 `var apidata=`，空的。同一个域名下有新旧两套接口，抓错就是整块空白。
#
# 三种基金三种表现，界面必须分清（都不是「取不到」）：
#   - 境内股票型：给 N 个季度 × 十几个行业，带「同类平均」与「较上期变动」；
#   - QDII：行业名用 GICS 口径（金融/房地产/消费者常用品），**没有**同类均值与变动；
#   - 债券型：`QuarterInfos` 为空 —— 债券基金不披露行业配置，这是不适用。

HYPZ_URL = "https://api.fund.eastmoney.com/f10/HYPZ"


def _hypz_raw(code: str) -> dict:
    """行业配置报文（带缓存）。单独抽出来，测试可以直接喂假报文。"""
    ck = f"hypz:{code}"
    hit = _F10_CACHE.get(ck)
    if hit and time.time() - hit[0] < _F10_TTL:
        return hit[1]
    r = sources._http_get(HYPZ_URL, {"fundCode": code, "year": "", "callback": ""},
                          timeout=20,
                          headers={"Referer": f"https://fundf10.eastmoney.com/hytz_{code}.html"})
    if r.status_code != 200:
        raise SourceError("eastmoney_f10", f"行业配置 HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        raise SourceError("eastmoney_f10", "行业配置返回非 JSON（疑似拦截页）") from None
    if not isinstance(data, dict):
        raise SourceError("eastmoney_f10", "行业配置报文结构不符")
    _F10_CACHE[ck] = (time.time(), data)
    return data


def industry_allocation(code: str, quarters: int = 4) -> dict:
    """基金行业配置：最新一季 + 环比变动 + 集中度。

    `weight` 存**小数**（0.884 = 88.4%），与 holdings_detail 的 `weight` 同口径 ——
    两个面板并排显示同一只基金的行业与个股占比，口径不一致就会对不上。
    `change_pp` 是**百分点差**（+31.59 表示比上季多 31.59 个百分点），
    它不是收益率，不能套 `pct()` 那个格式。
    """
    body = (_hypz_raw(code) or {}).get("Data") or {}
    qs = body.get("QuarterInfos") or []
    if not qs:
        return {
            "code": code, "applicable": False,
            "reason": "该基金不披露行业配置（债券/货币类基金无此口径）",
            "quarters": [], "latest": None, "concentration": None,
            "source": "eastmoney_f10",
        }

    out_quarters = []
    for q in qs[:max(1, quarters)]:
        items = []
        for x in (q.get("HYPZInfo") or []):
            items.append({
                "name": x.get("HYMC"),
                "weight": _pct(_f(x.get("ZJZBL"))),
                # 同类平均与环比变动：QDII 源里就是 null，留 None 不补 0
                "peer_weight": _pct(_f(x.get("SAMMVPCTNV"))),
                "change_pp": _f(x.get("PCTCP")),
                "value_wan": _f(x.get("SZ")),
            })
        items.sort(key=lambda it: it["weight"] or 0, reverse=True)
        out_quarters.append({
            "period": (q.get("JZRQ") or "")[:10] or None,
            "quarter": q.get("Quarter"),
            "items": items,
            "stock_weight": round(sum(it["weight"] or 0 for it in items), 6),
            "has_peer": any(it["peer_weight"] is not None for it in items),
        })

    latest = out_quarters[0]
    ws = [it["weight"] or 0 for it in latest["items"]]
    concentration = {
        "top1": round(ws[0], 6) if ws else None,
        "top3": round(sum(ws[:3]), 6) if ws else None,
        "top5": round(sum(ws[:5]), 6) if ws else None,
        # 单一行业超过 50% 就是「押赛道」，与「行业分散」是两种风险，
        # 用同一套评分去比会得出相反结论，所以单独给一个布尔值。
        "single_industry_dominant": bool(ws and ws[0] >= 0.5),
    }
    return {
        "code": code, "applicable": True, "reason": None,
        "name": body.get("ShortName"),
        "quarters": out_quarters,
        "latest": latest,
        "concentration": concentration,
        "source": "eastmoney_f10",
        "notes": [
            "占净值比例为小数（0.884 = 88.4%）",
            "较上期变动为百分点差，不是收益率",
        ] + ([] if latest["has_peer"] else ["该基金源方未提供同类平均，无法做行业超低配比较"]),
    }


# --------------------------------------------------------------- 申赎费阶梯
#
# 费率表在 `fundf10.eastmoney.com/jjfl_{code}.html` 的静态 HTML 里（不是 JSON）。
# 申购那段每行是 `<strike>原价</strike> | 优惠价`，赎回那段是持有天数区间。
# **两个公式要按源方口径算**，不能用「金额 × 费率」：
#   前端申购费 = 申购金额 − 申购金额 /（1 + 费率）
#   赎回费 = 赎回金额 × 费率
# 差别不小：买 1 万、费率 0.15%，按乘法算 15 元，按源方公式是 14.98 元。
# 单笔差 2 分钱无所谓，但把「申购费」写成乘法会在对账时永远差一点点。

FEE_URL = "https://fundf10.eastmoney.com/jjfl_{code}.html"

# 段标题后面可能紧跟 `<a name="shfl"></a>`（赎回那段就有），所以不能要求
# 紧接 `</label>` —— 写成「标签 + 文字」再靠下一段的位置切块才稳。
_FEE_SECTION = re.compile(r'<label class="left">(认购费率|申购费率|赎回费率)')
_FEE_ROW = re.compile(r"<tr><td[^>]*>(.*?)</td><td[^>]*>(.*?)</td></tr>", re.S)
# 源方用这些占位符表示「这一档没有区间」（即不分档，单一费率）
_PLACEHOLDER_LABEL = {"---", "--", "-", "—", "－", ""}


def _strip(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").replace("&nbsp;", " ").strip()


def _amount_range(text: str) -> tuple[float | None, float | None]:
    """「小于100万元」「大于等于100万元，小于500万元」→ (0, 1_000_000)。

    区间**只用于查找**（用户输入金额落在哪一档），不参与费率计算。
    解析不出来就给 (None, None)，由调用方按「无法判定」处理，不猜一个区间。
    """
    t = text.replace("，", ",").replace(" ", "")
    def one(seg: str) -> float | None:
        m = re.search(r"([\d.]+)\s*万?元", seg)
        if not m:
            return None
        v = float(m.group(1))
        return v * 10000 if ("万" in m.group(0)) else v
    lo = hi = None
    if "小于" in t and "大于" not in t:
        hi = one(t)
        lo = 0.0
    elif "大于等于" in t and "小于" in t:
        parts = t.split(",")
        lo = one(parts[0])
        hi = one(parts[1]) if len(parts) > 1 else None
    elif "大于等于" in t:
        lo = one(t)
    return lo, hi


def _days_range(text: str) -> tuple[float | None, float | None]:
    """「小于等于6天」「大于等于7天，小于等于364天」→ (0, 6) / (7, 364)。"""
    t = text.replace("，", ",").replace(" ", "")
    nums = [float(x) for x in re.findall(r"(\d+)\s*天", t)]
    if not nums:
        return None, None
    if "大于等于" in t and len(nums) >= 2:
        return nums[0], nums[1]
    if "大于等于" in t:
        return nums[0], None
    return 0.0, nums[0]


def _rate(text: str) -> tuple[float | None, float | None]:
    """费率文本 → (费率%, 每笔固定费)。

    `1.50%` → (1.5, None)；`每笔1000元` → (None, 1000)。
    固定费档（1000 万以上）**必须单独表示**：把它当成 1000% 会让费率表算出
    一笔 10 亿的申购费。
    """
    t = _strip(text)
    if "每笔" in t:
        v = _f(re.search(r"([\d.]+)", t).group(1)) if re.search(r"([\d.]+)", t) else None
        return None, v
    m = re.search(r"([\d.]+)\s*%", t)
    if m:
        return _f(m.group(1)), None
    # 无百分号的裸数字（极少见）也按费率处理，但仍然是百分数口径
    v = _f(t)
    return v, None


def _fee_page(code: str) -> str:
    """费率页 HTML（带缓存）。费率只在基金公司调整时变，缓存半小时足够。"""
    ck = f"fee:{code}"
    hit = _F10_CACHE.get(ck)
    if hit and time.time() - hit[0] < _F10_TTL:
        return hit[1]
    url = FEE_URL.format(code=code)
    r = sources._http_get(url, None, timeout=20,
                          headers={"Referer": "https://fundf10.eastmoney.com/"})
    if r.status_code != 200:
        raise SourceError("eastmoney_f10", f"费率表 HTTP {r.status_code}")
    text = r.text
    if "jjfl" not in text:
        raise SourceError("eastmoney_f10", "费率表返回里没有 jjfl 区块（疑似拦截页）")
    _F10_CACHE[ck] = (time.time(), text)
    return text


def fee_ladder(code: str) -> dict:
    """申购/赎回费率阶梯 + 按源方公式算出的示例。

    「买 1 万到底扣多少」是这类页面唯一被真正用到的信息，所以要在这里算，
    而不是丢一张表让用户自己乘 —— 自己乘就会用错公式（见上面的注释）。
    """
    text = _fee_page(code)

    sections: dict[str, list[dict]] = {"subscribe": [], "purchase": [], "redeem": []}
    names = {"认购费率": "subscribe", "申购费率": "purchase", "赎回费率": "redeem"}
    hits = list(_FEE_SECTION.finditer(text))
    for i, m in enumerate(hits):
        key = names[m.group(1)]
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        block = text[m.end():end]
        rows = []
        for row in _FEE_ROW.finditer(block):
            label, rate_cell = _strip(row.group(1)), row.group(2)
            if not label or "%" not in rate_cell and "每笔" not in rate_cell:
                continue
            if key == "redeem":
                lo, hi = _days_range(label)
                rate, fixed = _rate(rate_cell)
                rows.append({"label": label, "days_from": lo, "days_to": hi,
                             "rate_pct": rate, "fixed": fixed,
                             "discount_pct": None})
            else:
                lo, hi = _amount_range(label)
                # 申购那格是「原价 | 优惠价」，认购与赎回只有一列
                parts = rate_cell.split("|")
                rate, fixed = _rate(parts[0])
                disc = _rate(parts[1])[0] if len(parts) > 1 else None
                rows.append({"label": label, "amount_from": lo, "amount_to": hi,
                             "rate_pct": rate, "fixed": fixed,
                             "discount_pct": disc})
        sections[key] = rows

    # 不分档的费率：源方（如 008764 这只 C 类/QDII）在「适用金额」那一格写
    # 的就是 `---`，费率 0.00%。原样透出会让界面出现一行「--- | 0.00%」，
    # 看着像解析失败；这里把它标成「不分档」，并让示例计算也能命中。
    for key, lo_key, hi_key in (
        ("subscribe", "amount_from", "amount_to"),
        ("purchase", "amount_from", "amount_to"),
        ("redeem", "days_from", "days_to"),
    ):
        for row in sections[key]:
            if row["label"] in _PLACEHOLDER_LABEL and row.get(lo_key) is None and row.get(hi_key) is None:
                row["label"] = "不分档"
                row["flat"] = True

    purchase = sections["purchase"]
    redeem = sections["redeem"]
    subscribe = sections["subscribe"]
    # 注脚按「这段到底有没有」逐条给：给一个没有申购阶梯的场内 ETF 讲
    # 「申购费 = 金额 − 金额/(1+费率)」只会让人以为是自己没找到那张表。
    notes: list[str] = []
    if purchase:
        notes.append("申购费按「金额 − 金额/(1+费率)」计，不是「金额 × 费率」")
        notes.append("优惠费率为天天基金渠道口径，其他渠道以该渠道公告为准")
    if redeem:
        notes.append("赎回费按持有份额先进先出计算持有天数")
    if any(r.get("flat") for r in purchase):
        notes.append("该基金申购费不分档，按单一费率计（源方未给金额区间）")
    # 场内 ETF 只有募集期的认购阶梯，没有申购/赎回阶梯（买卖按券商佣金计）。
    # 早先 `applicable` 只认 purchase/redeem，于是 510300 明明取到 3 档认购费率，
    # 却被判成「未披露」整块丢掉 —— 取到了说没有，比取不到更糟。
    if subscribe and not purchase and not redeem:
        notes.append("该基金只在募集期披露认购费率；场内买卖按券商佣金计，"
                     "没有申购/赎回阶梯")
    return {
        "code": code,
        "applicable": bool(purchase or subscribe or redeem),
        "reason": None if (purchase or subscribe or redeem) else "该基金费率页未披露费率",
        "purchase": purchase,
        "subscribe": subscribe,
        "redeem": redeem,
        "examples": _fee_examples(purchase, redeem),
        "source": "eastmoney_f10",
        "notes": notes,
    }


def pick_tier(rows: list[dict], field_lo: str, field_hi: str, v: float) -> dict | None:
    """在阶梯里找出 `v` 落在哪一档。区间缺失的档跳过，不猜。

    例外是 `flat` 档（源方只写一行 `---` 的「不分档」费率）：它没有金额/天数
    区间，但对任意取值都成立，所以直接命中。
    """
    for row in rows:
        lo, hi = row.get(field_lo), row.get(field_hi)
        if lo is None:
            if row.get("flat"):
                return row
            continue
        if v >= lo and (hi is None or v <= hi):
            return row
    return None


def _fee_examples(purchase: list[dict], redeem: list[dict]) -> dict:
    """两个最常被问到的数字：买 1 万扣多少、持 30 天赎多少。

    用**优惠费率**（用户实际付的），同时把原费率一并给出 —— 只给优惠价会让人
    以为产品本身降费了，其实那是渠道补贴。
    """
    out: dict[str, Any] = {}
    amt = 10000.0
    tier = pick_tier(purchase, "amount_from", "amount_to", amt)
    if tier:
        rate = tier.get("discount_pct") if tier.get("discount_pct") is not None \
            else tier.get("rate_pct")
        if tier.get("fixed") is not None:
            fee = tier["fixed"]
        elif rate is not None:
            # 源方公式：前端申购费 = 金额 − 金额/(1+费率)
            fee = amt - amt / (1 + rate / 100)
        else:
            fee = None
        if fee is not None:
            out["purchase_10000"] = {
                "amount": amt, "fee": round(fee, 2),
                "net": round(amt - fee, 2),
                "rate_pct": rate, "source_rate_pct": tier.get("rate_pct"),
            }
    hold = 30.0
    tier = pick_tier(redeem, "days_from", "days_to", hold)
    if tier and tier.get("rate_pct") is not None:
        out["redeem_30d"] = {
            "days": hold, "rate_pct": tier["rate_pct"],
            "fee_on_10000": round(amt * tier["rate_pct"] / 100, 2),
        }
    return out


# --------------------------------------------------------------- 盘中测算
#
# 官方盘中估值已经取不到了：`fundgz.1234567.com.cn/js/{code}.js` 现在返回
# 东财的「页面未找到」HTML，基金页上的「净值估算」整块也被源方注释掉了
# （境内主动基金、指数基金、QDII 都是）。这不是本平台的取数缺陷，是源方停用。
#
# 所以这里给的是**另一件事**，名字也必须跟着改：按最近季报的前十大重仓股
# 实时涨跌加权求和 ⇒ 「重仓股加权涨跌」。它有两个硬边界，必须写在界面上：
#   1. 只覆盖前十大，未覆盖的净值部分按 0 变动计入（不放大、不外推）；
#   2. 季报滞后：持仓可能已经调过，越靠近季末越准。
# 把这两个边界写清楚，它就是一个有用的盘中锚；不写，它就是假的「估算净值」。


def intraday_estimate(code: str) -> dict:
    """场外基金：重仓股加权涨跌（不是官方估值）。"""
    hd = holdings_detail(code)
    stocks = hd.get("stocks") or []
    if not stocks:
        return {
            "code": code, "applicable": False,
            "reason": "该基金未披露股票持仓（债券/货币类基金无此项）",
            "contributions": [], "est_change_pct": None, "coverage": None,
            "source": "eastmoney_f10",
        }

    codes = [s["code"] for s in stocks
             if s.get("a_share") and re.fullmatch(r"\d{6}", s.get("code") or "")]
    quotes: dict[str, dict] = {}
    quote_error = None
    if codes:
        try:
            got = sources.fetch_quotes(codes)
            quotes = {r["code"]: r for r in got.get("rows") or []}
        except SourceError as e:
            # 行情取不到不能静默当成「0 变动」——那会让估算恒等于 0，
            # 看着像「今天没涨没跌」，是最危险的一种假数据。
            quote_error = str(e)

    if not codes:
        # QDII：持仓是境外标的，A 股行情源没有报价。这是「不适用」，
        # 不是「取不到」，也不该显示成 0% —— 越南/美股当天涨跌跟 A 股无关。
        return {
            "code": code, "applicable": False,
            "reason": "重仓股均为境外标的，行情源不提供实时报价",
            "report_date": hd.get("report_date"),
            "contributions": [], "est_change_pct": None, "coverage": None,
            "source": "eastmoney_f10",
        }

    contributions = []
    covered_w = 0.0
    weighted = 0.0
    for s in stocks:
        q = quotes.get(s["code"])
        w = s.get("weight") or 0.0
        chg = (q or {}).get("change_pct")
        part = None if (chg is None or not w) else w * chg / 100
        if part is not None:
            covered_w += w
            weighted += part
        contributions.append({
            "code": s["code"], "name": s.get("name"), "weight": w,
            "change_pct": chg, "contribution": None if part is None else round(part, 6),
            "price": (q or {}).get("price"),
        })

    contributions.sort(key=lambda c: abs(c["contribution"] or 0), reverse=True)
    coverage = round(covered_w, 6) if covered_w else None
    return {
        "code": code, "applicable": True, "reason": None,
        "report_date": hd.get("report_date"),
        "holdings_coverage": hd.get("coverage"),
        "coverage": coverage,
        # 覆盖度决定这个数字能当多大的事：主动基金前十大常占 60%~75%，
        # 沪深300ETF 只占 22%（300 只票前十里装不下），后者基本没有参考价值。
        # 分档写在数据里，界面才能给出「仅作方向参考」而不是把它当净值估算。
        "confidence": ("high" if (coverage or 0) >= 0.50
                       else "medium" if (coverage or 0) >= 0.30
                       else "low"),
        # 估算涨跌用**百分数**（1.23 = +1.23%）：与 sources 的 change_pct 同口径，
        # 前端 pct() 直接吃，不必再乘 100。
        "est_change_pct": round(weighted * 100, 4) if covered_w else None,
        "contributions": contributions,
        "missing": [c["code"] for c in contributions if c["change_pct"] is None],
        "quote_error": quote_error,
        "source": "eastmoney_f10+quotes",
        "notes": [
            "按最近季报前十大重仓股实时涨跌加权，不是官方净值估算",
            "未覆盖的净值部分按 0 变动计入，不做外推",
            "季报持仓有时滞，调仓后偏差会变大",
        ],
    }
