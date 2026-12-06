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


def otc_detail(code: str) -> dict:
    """场外基金详情。一次 pingzhongdata 拿全，避免多次往返。"""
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
        managers.append({
            "name": m.get("name"), "star": m.get("star"),
            "work_time": m.get("workTime"), "fund_size": m.get("fundSize"),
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

    return {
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


def exchange_detail(code: str, market: str) -> dict:
    """场内 ETF/LOF 详情：用日K + 同一套指标，形状向场外看齐。"""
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
    return {
        "code": code, "key": f"{market}{code}",
        "name": (quote or {}).get("name"),
        "kind": sources.classify_kind(code, market), "market": market,
        "nav": {"points": points[-1200:], "total": len(points),
                "latest": points[-1]["nav"], "latest_date": points[-1]["date"]},
        "metrics": metrics_from_nav(points),
        "quote": quote,
        "source": src,
    }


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
