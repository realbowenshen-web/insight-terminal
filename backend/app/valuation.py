"""估值与性价比 —— 回答"现在贵不贵、值不值得买"。

投资者判断"贵不贵"有四个层次，这里全给，且**每层都标明口径**：

  1. 个股贵不贵      → 自身 PE/PB 在**自己历史**里的分位（比同行比更可靠）
  2. 指数贵不贵      → 指数 PE/PB 历史分位（宽基/行业/主题都覆盖）
  3. 股票 vs 债券    → 股债性价比 ERP = 盈利收益率(1/PE) − 10 年期国债
  4. 全市场贵不贵    → 各指数估值分位的分布（多少指数低估/高估）

为什么不能只用"PE 绝对值"：PE 15 对银行是贵、对科技是白菜。
**同一只标的的历史分位**才是可比口径 —— 这也是"估值分位"这个词的本意。

口径与铁律：
  - 分位 = 历史样本中**小于等于当日值**的占比，0~1，越大越贵；
  - 样本不足 250 个交易日（约一年）**不出分位**，返回 None 并说明 ——
    用 30 个点算出来的"分位"是噪音，不是估值；
  - 指数与个股的 PE 口径不同源（蛋卷 vs 雪球），**绝不混算**，
    各自带 `source` 字段；
  - 所有比率一律小数（0.6692 = 66.92%），前端统一乘 100。
"""
from __future__ import annotations

import time
from typing import Any

import requests

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

#: 算分位至少要这么多个样本（约一年交易日）。少于它就不给分位。
MIN_SAMPLES = 250

_session = requests.Session()
_session.headers.update({"User-Agent": UA})


class ValuationError(Exception):
    def __init__(self, source: str, reason: str):
        self.source = source
        super().__init__(f"[{source}] {reason}")


# ---------------------------------------------------------------- 纯函数（可单测）

def pct_rank(series: list[float], value: float | None) -> float | None:
    """`value` 在 `series` 里的分位（0~1）。

    口径：`count(x <= value) / n`。含等号 —— 当日值就是历史最高价时给 1.0，
    而不是 0.99xxxx。样本不足 `MIN_SAMPLES` 返回 None：
    分位是**统计量**，样本太少时它没有任何意义，给个数字反而害人。
    """
    if value is None:
        return None
    vals = [x for x in series if x is not None]
    if len(vals) < MIN_SAMPLES:
        return None
    return sum(1 for x in vals if x <= value) / len(vals)


def erp(pe: float | None, bond_yield: float | None) -> float | None:
    """股债性价比（超额收益）＝ 1/PE − 10Y 国债收益率。

    `bond_yield` 传**小数**（1.558% 传 0.01558）。PE 为负或 0（亏损）
    一律返回 None —— 亏损股的"盈利收益率"是负的，算出来的 ERP 没有经济含义，
    报出来只会让人以为"股票比债券还差"，那是误读。
    """
    if pe is None or bond_yield is None or pe <= 0:
        return None
    return 1.0 / pe - bond_yield


def grade_of(pct: float | None) -> str | None:
    """分位 → 人话。阈值与本文件顶部口径一致，前端不再重复判断。"""
    if pct is None:
        return None
    if pct < 0.20:
        return "低估"
    if pct < 0.40:
        return "偏低"
    if pct < 0.60:
        return "中性"
    if pct < 0.80:
        return "偏高"
    return "高估"


# ---------------------------------------------------------------- 国债收益率

#: 东财 `RPTA_WEB_TREASURYYIELD` 的字段 → 期限。
#: 怎么确认的：页面 JS（`/newstatic/js/cjsj/zmgzsyl.js`）里 12 个 name 与字段
#: 按顺序一一对应，且"中国10年-2年"字段值 = 1.558 − 1.168 = 0.39 正好吻合。
#: 改这里之前先去把那段 JS 再看一遍 —— 猜字段名会把 30 年当成 10 年。
_YIELD_FIELDS = {
    "cn": {"2y": "EMM00588704", "5y": "EMM00166462",
           "10y": "EMM00166466", "30y": "EMM00166469"},
    "us": {"2y": "EMG00001306", "5y": "EMG00001308",
           "10y": "EMG00001310", "30y": "EMG00001312"},
}


def bond_yield(days: int = 60) -> dict:
    """中美国债收益率曲线（最近 `days` 个交易日，含 DuckDB 快照备灾）。"""
    from . import resilience
    ck = f"val:bond_yield:{days}"
    t0 = time.perf_counter()
    try:
        r = _session.get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params={"reportName": "RPTA_WEB_TREASURYYIELD", "columns": "ALL",
                    "pageSize": max(days, 1), "sortColumns": "SOLAR_DATE",
                    "sortTypes": -1},
            timeout=12)
        data = r.json()
    except Exception as e:  # noqa: BLE001 - 网络/解析都归为源故障
        resilience.record_failure("eastmoney_dc", str(e))
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict):
            return {**cached[0], "source": "eastmoney_yield(备灾快照)"}
        raise ValuationError("eastmoney_yield", f"网络或解析失败: {e}") from None
    if data.get("success") is False:
        resilience.record_failure("eastmoney_dc", str(data.get("message")))
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict):
            return {**cached[0], "source": "eastmoney_yield(备灾快照)"}
        raise ValuationError("eastmoney_yield", str(data.get("message") or "报表查询失败"))
    rows = ((data.get("result") or {}).get("data")) or []
    if not rows:
        resilience.record_failure("eastmoney_dc", "返回空行集")
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict):
            return {**cached[0], "source": "eastmoney_yield(备灾快照)"}
        raise ValuationError("eastmoney_yield", "返回空行集")
    resilience.record_success("eastmoney_dc", (time.perf_counter() - t0) * 1000.0)

    def pick(row: dict, group: str) -> dict:
        return {k: _f(row.get(f)) for k, f in _YIELD_FIELDS[group].items()}

    latest = rows[0]
    hist = [{"date": (x.get("SOLAR_DATE") or "")[:10], **pick(x, "cn")}
            for x in reversed(rows)]
    cn, us = pick(latest, "cn"), pick(latest, "us")
    out = {
        "date": (latest.get("SOLAR_DATE") or "")[:10],
        "cn": cn, "us": us,
        "cn_10y_minus_2y": (cn["10y"] - cn["2y"]) if None not in (cn["10y"], cn["2y"]) else None,
        "us_10y_minus_2y": (us["10y"] - us["2y"]) if None not in (us["10y"], us["2y"]) else None,
        "cn_us_10y_spread": (cn["10y"] - us["10y"]) if None not in (cn["10y"], us["10y"]) else None,
        "history": hist[-days:],
        "source": "eastmoney_yield",
    }
    resilience.cache_save(ck, out, "eastmoney_yield")
    return out


# ---------------------------------------------------------------- 指数估值（蛋卷）

def index_valuation(code: str) -> dict:
    """单个指数的估值 + 历史分位。`code` 形如 `SH000300` / `SZ399006`。

    数据源是蛋卷（雪球旗下）的指数估值接口 —— 它直接给 `pe_percentile`，
    分位口径是**该指数自有的全部历史**，比自己拿 5 年日线算更贴近行业惯例。
    """
    sym = _norm_index(code)
    try:
        r = _session.get(f"https://danjuanfunds.com/djapi/index_eva/detail/{sym}",
                         headers={"Referer": "https://danjuanfunds.com/"}, timeout=10)
        j = r.json()
    except Exception as e:  # noqa: BLE001
        raise ValuationError("danjuan", f"网络或解析失败: {e}") from None
    d = j.get("data") or {}
    if not d or not d.get("name"):
        raise ValuationError("danjuan", f"{sym} 无估值数据")
    pe, pb = _f(d.get("pe")), _f(d.get("pb"))
    pe_pct, pb_pct = _f(d.get("pe_percentile")), _f(d.get("pb_percentile"))
    return {
        "code": sym, "name": d.get("name"),
        "pe": pe, "pb": pb,
        "pe_percentile": pe_pct, "pb_percentile": pb_pct,
        # pe=0 是源方"该指数不适用 PE"的占位（如地产），别当便宜的 0 倍
        "pe_valid": bool(pe),
        "grade": grade_of(pe_pct if pe_pct is not None else pb_pct),
        "roe": _f(d.get("roe")),
        "dividend_yield": _f(d.get("yeild")),
        "date": d.get("date"),
        "source": "danjuan",
    }


def index_valuation_list(limit: int = 200) -> dict:
    """全部指数的估值分位（含 DuckDB 持久化快照备灾兜底）。"""
    from . import resilience
    ck = f"val:index_list:{limit}"
    t0 = time.perf_counter()
    try:
        r = _session.get("https://danjuanfunds.com/djapi/index_eva/dj",
                         headers={"Referer": "https://danjuanfunds.com/"}, timeout=12)
        j = r.json()
    except Exception as e:  # noqa: BLE001
        resilience.record_failure("danjuan", str(e))
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict):
            return {**cached[0], "source": "danjuan(备灾快照)"}
        raise ValuationError("danjuan", f"网络或解析失败: {e}") from None
    items = ((j.get("data") or {}).get("items")) or []
    if not items:
        resilience.record_failure("danjuan", "返回空列表")
        cached = resilience.cache_load(ck)
        if cached and isinstance(cached[0], dict):
            return {**cached[0], "source": "danjuan(备灾快照)"}
        raise ValuationError("danjuan", "返回空列表")
    resilience.record_success("danjuan", (time.perf_counter() - t0) * 1000.0)
    out = []
    for d in items:
        pe, pb = _f(d.get("pe")), _f(d.get("pb"))
        pe_pct, pb_pct = _f(d.get("pe_percentile")), _f(d.get("pb_percentile"))
        out.append({
            "code": d.get("index_code"), "name": d.get("name"),
            "pe": pe if pe else None, "pb": pb,
            "pe_percentile": pe_pct if pe else None,
            "pb_percentile": pb_pct,
            "grade": grade_of(pe_pct) if pe else grade_of(pb_pct),
            "dividend_yield": _f(d.get("yeild")),
            "date": d.get("date"), "source": "danjuan",
        })
    out.sort(key=lambda x: (x["pe_percentile"] is None, x["pe_percentile"] or 0))
    dist: dict[str, int] = {}
    for x in out:
        g = x["grade"] or "无数据"
        dist[g] = dist.get(g, 0) + 1
    res = {"items": out[:limit], "total": len(out),
           "truncated": len(out) > limit, "distribution": dist,
           "source": "danjuan"}
    resilience.cache_save(ck, res, "danjuan")
    return res


def equity_bond_spread(indices: list[str] | None = None) -> dict:
    """股债性价比：各宽基指数的盈利收益率相对 10Y 国债的超额。

    ERP 越高，股票相对债券越便宜。它不是择时信号，是**仓位倾向**的参考：
    ERP 处于历史高位时，长期资金往股票偏的胜率更高。
    """
    indices = indices or ["SH000300", "SH000905", "SH000852", "SZ399006"]
    y = bond_yield(days=1)
    # 🔴 单位换算：`bond_yield` 回的是**百分数**（1.558 表示 1.558%），
    # 而 `erp()` 要的是小数（0.01558）。不除 100 会把 ERP 算成 -148%，
    # 屏幕上就是"股票比债券贵 148 个点"这种完全不成立的结论。
    ten_pct = y["cn"]["10y"]
    ten = None if ten_pct is None else ten_pct / 100
    rows = []
    for c in indices:
        try:
            v = index_valuation(c)
        except ValuationError as e:
            rows.append({"code": c, "name": None, "pe": None, "erp": None,
                         "error": str(e), "source": None})
            continue
        rows.append({
            "code": c, "name": v["name"], "pe": v["pe"],
            "earnings_yield": (1.0 / v["pe"]) if v["pe"] else None,
            "erp": erp(v["pe"], ten),
            "pe_percentile": v["pe_percentile"], "grade": v["grade"],
            "source": v["source"],
        })
    return {"bond_10y": ten_pct, "bond_date": y["date"], "rows": rows,
            "note": "ERP = 1/PE − 10Y国债；亏损(PE≤0)不给值",
            "source": "danjuan+eastmoney_yield"}


# ---------------------------------------------------------------- 个股估值（雪球）

_xq = requests.Session()
_xq.headers.update({"User-Agent": UA, "Referer": "https://xueqiu.com/"})
_xq_ready = False


def _xq_boot() -> None:
    """雪球接口要 cookie，否则 400。进程内只取一次。"""
    global _xq_ready
    if _xq_ready:
        return
    try:
        _xq.get("https://xueqiu.com/", timeout=8)
        _xq_ready = True
    except Exception as e:  # noqa: BLE001
        raise ValuationError("xueqiu", f"获取 cookie 失败: {e}") from None


def stock_valuation(code: str, market: str, days: int = 1250) -> dict:
    """个股 PE/PB 的**自身历史分位**（默认近 5 年 ≈1250 个交易日）。

    为什么不跟同行比：同行里有一堆亏损股把中位数拉偏，而"这家公司自己历史上
    给过多少倍 PE"是市场对它的定价习惯，更稳。同行对比放在 `peers()` 里另算。
    """
    _xq_boot()
    sym = f"{market}{code}".upper()
    begin = int((time.time() + 86400) * 1000)   # 必须传未来时间 + 负 count（血证：begin=0 回空）
    try:
        r = _xq.get("https://stock.xueqiu.com/v5/stock/chart/kline.json",
                    params={"symbol": sym, "begin": begin, "period": "day",
                            "type": "before", "count": -abs(days),
                            "indicator": "kline,pe,pb"}, timeout=12)
        j = r.json()
    except Exception as e:  # noqa: BLE001
        raise ValuationError("xueqiu", f"网络或解析失败: {e}") from None
    d = j.get("data") or {}
    cols = d.get("column") or []
    items = d.get("item") or []
    if not items or "pe" not in cols:
        raise ValuationError("xueqiu", f"{sym} 无估值序列")

    i_pe, i_pb, i_ts, i_close = cols.index("pe"), cols.index("pb"), cols.index("timestamp"), cols.index("close")
    pes = [x[i_pe] for x in items if isinstance(x[i_pe], (int, float)) and x[i_pe] > 0]
    pbs = [x[i_pb] for x in items if isinstance(x[i_pb], (int, float)) and x[i_pb] > 0]
    cur_pe = items[-1][i_pe] if isinstance(items[-1][i_pe], (int, float)) else None
    cur_pb = items[-1][i_pb] if isinstance(items[-1][i_pb], (int, float)) else None
    pe_pct = pct_rank(pes, cur_pe if cur_pe and cur_pe > 0 else None)
    pb_pct = pct_rank(pbs, cur_pb if cur_pb and cur_pb > 0 else None)

    def med(v: list[float]) -> float | None:
        if not v:
            return None
        s = sorted(v)
        n = len(s)
        return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2

    return {
        "code": code, "market": market, "symbol": sym,
        "pe": cur_pe, "pb": cur_pb,
        "pe_percentile": pe_pct, "pb_percentile": pb_pct,
        "grade": grade_of(pe_pct if pe_pct is not None else pb_pct),
        "pe_median": med(pes), "pb_median": med(pbs),
        "pe_min": min(pes) if pes else None, "pe_max": max(pes) if pes else None,
        "samples": len(pes),
        "window_days": days,
        "sufficient": pe_pct is not None,
        "note": None if pe_pct is not None else
                f"历史样本仅 {len(pes)} 个（需 ≥{MIN_SAMPLES}），不提供分位",
        "source": "xueqiu",
    }


# ---------------------------------------------------------------- 组合层：整体贵不贵

def portfolio_valuation(positions: list[dict]) -> dict:
    """把持仓的估值分位按权重加权 —— 回答"我这套组合整体贵不贵"。

    只统计**有 PE 且有分位**的股票/指数标的；ETF 与场外基金不参与
    （它们的 PE 是底层成分股的加权，口径不同，混进来会让加权值失真）。
    参与率单独回传，用户能看出这个结论覆盖了多少仓位。
    """
    rows, wsum, psum = [], 0.0, 0.0
    for p in positions:
        if not p.get("priced") or p.get("kind") not in ("stock", "index"):
            continue
        try:
            v = stock_valuation(p["code"], p["market"])
        except ValuationError as e:
            rows.append({"key": p.get("key"), "name": p.get("name"),
                         "weight": p.get("weight"), "pe": None,
                         "pe_percentile": None, "error": str(e)})
            continue
        w = p.get("weight") or 0
        rows.append({"key": p.get("key"), "name": p.get("name"), "weight": w,
                     "pe": v["pe"], "pe_percentile": v["pe_percentile"],
                     "grade": v["grade"], "error": None})
        if v["pe_percentile"] is not None:
            wsum += w
            psum += w * v["pe_percentile"]
    covered = sum(r["weight"] or 0 for r in rows if r.get("pe_percentile") is not None)
    return {
        "weighted_percentile": (psum / wsum) if wsum else None,
        "grade": grade_of(psum / wsum) if wsum else None,
        "coverage": covered,          # 有权重又有分位的仓位占比
        "rows": rows,
        "note": "仅股票/指数参与；ETF 与场外基金口径不同，不混算",
    }


# ---------------------------------------------------------------- 内部

def _norm_index(code: str) -> str:
    """`000300` → `SH000300`，`399006` → `SZ399006`，已是前缀的原样返回。"""
    c = (code or "").strip().upper()
    if c.startswith(("SH", "SZ", "CSI", "HK")):
        return c
    if c.startswith("399") or c.startswith("159"):
        return "SZ" + c
    return "SH" + c


def _f(v: Any) -> float | None:
    if v is None or v == "" or v == "-":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
