"""财务基本面：单只标的的「主要指标」时间序列 + 全市场单期「业绩报表」。

两条口径必须先说清，否则每一个数字都会被读错：

1. **报告期是「年初至今累计」，不是单季。** 三季报的 1332 亿是 1-9 月合计，
   拿它跟去年三季报比才是同比。要看单季变化，用源里单独给的
   `DJD_TOI_YOY`（单季营收同比）—— 不用单季环比，季节性太强。
2. **比率字段源里就是百分数。** `ROEJQ=24.47` 是 24.47%，`YSTZ=1.82` 是 1.82%，
   与 analytics「收益一律小数」的口径**相反**。这里原样保留百分数并把字段名
   统一带 `_pct`，杜绝下游再乘一次 100（多乘一次就是「ROE 2447%」）。
3. **金融业没有毛利率。** 银行/保险的 `XSMLL` 在源里就是 null —— 这是
   「该行业不适用」，不是「取不到」，界面显示「—」，筛选时按不满足处理并单独计数。
"""
from __future__ import annotations

import time
from datetime import date
from typing import Any

from .sources import (KIND_STOCK, SourceError, _datacenter_rows, _get_json, _num,
                      classify_kind)

#: 东财 F10「主要财务指标」——按报告期，一页 9 期。
F10_URL = ("https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/"
           "ZYZBAjaxNew")

#: 东财数据中心「业绩报表」——单期全市场，同一个源的另一条端点。
PERF_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
PERF_REPORT = "RPT_LICO_FN_CPD"

#: 单页硬上限 500。实测 `pageSize=1000/2000` 都只回 500 行（与 `clist` 同款陷阱）：
#: 不按 pages 翻页就只是「业绩最好的前 500 只」。
PAGE_SIZE = 500

#: 翻页防御上限。源把 pages 报成天文数字时不能死循环，截断要能被看见。
MAX_PAGES = 15

#: 全市场业绩快照的缓存时长。一期财报在一天里不会变，但选股要连点几次。
CACHE_TTL = 600

#: 判断「这一期财报已经基本披露完」的覆盖率门槛。低于它说明该期刚开闸，
#: 只有个别公司交卷 —— 用它选股等于把「还没披露」当成「不合格」。
MIN_COVERAGE = 3000

#: 归一化后的每期字段。两个端点（F10 / 业绩报表）**必须产出同一套键**，
#: 否则降级时界面会读到 None 而不是「这个字段降级源没有」。
PERIOD_KEYS = (
    "period",                    # 报告期 YYYY-MM-DD
    "period_label",              # 2026三季报
    "report_type",               # 三季报
    "notice_date",               # 披露日
    "revenue",                   # 营业总收入（元，年初至今累计）
    "revenue_yoy_pct",           # 营收同比 %
    "net_profit",                # 归母净利润（元，累计）
    "net_profit_yoy_pct",        # 归母净利同比 %
    "net_profit_deduct",         # 扣非归母净利（元，累计）
    "net_profit_deduct_yoy_pct",  # 扣非同比 %
    "roe_pct",                   # 加权 ROE %
    "roic_pct",                  # 投入资本回报率 %
    "gross_margin_pct",          # 毛利率 %
    "net_margin_pct",            # 净利率 %
    "debt_ratio_pct",            # 资产负债率 %
    "eps",                       # 基本每股收益（元）
    "bps",                       # 每股净资产（元）
    "ocfps",                     # 每股经营现金流（元）
    "ocf_to_profit",             # 经营现金流 / 净利润（倍）
    "ocf_to_profit_basis",       # 上面那个数怎么来的：「源口径」或「每股推算」
    "profit_quality",            # 扣非 / 归母（倍），越接近 1 越好
    "sales_cash_to_revenue",     # 销售收现 / 营业收入（倍），低于 1 说明收入没变成钱
    "receivable_days",           # 应收账款周转天数（源方口径，与营收增速配对看）
    "inventory_days",            # 存货周转天数
    "q_revenue_yoy_pct",         # 单季营收同比 %
    "q_profit_yoy_pct",          # 单季净利同比 %
)

#: 上屏处的口径说明。**只此一份**：接口、选股诊断、界面脚注都读它，
#: 免得三个地方各写一句、互相矛盾。
NOTES = (
    "报告期为年初至今累计，不是单季",
    "所有比率字段为百分数（ROE 24.47 即 24.47%）",
    "金融业无毛利率口径，显示「—」属该行业不适用",
)


def _r4(v: Any) -> float | None:
    n = _num(v)
    return None if n is None else round(n, 4)


def _day(v: Any) -> str | None:
    s = str(v or "")[:10]
    return s or None


def _sym(code: str, market: str) -> str:
    """F10 的代码格式是「大写市场前缀 + 6 位代码」，如 SH600519 / SZ000001 / BJ920002。

    market 是小写短名；场外基金的 `of` 在这里无意义（基金没有财报），
    由调用方先挡掉。
    """
    return f"{market.upper()}{code}"


# --------------------------------------------------------------------------
# 单只：主要指标时间序列
# --------------------------------------------------------------------------

def _from_f10(r: dict) -> dict:
    """F10 主要指标 → 归一化一期。字段最全，是首选口径。"""
    revenue = _num(r.get("TOTALOPERATEREVE"))
    profit = _num(r.get("PARENTNETPROFIT"))
    deduct = _num(r.get("KCFJCXSYJLR"))
    eps = _num(r.get("EPSJB"))
    ocfps = _num(r.get("MGJYXJJE"))

    # 经营现金流/净利：优先用源算好的 NCO_NETPROFIT；缺了才用每股口径推。
    # 「怎么来的」必须跟着回传 —— 两套算法的结果不等（茅台 1.26 vs 1.31），
    # 不标注就等于让用户以为一直是同一个口径。
    ocf_ratio = _r4(r.get("NCO_NETPROFIT"))
    basis = "源口径" if ocf_ratio is not None else None
    if ocf_ratio is None and eps not in (None, 0) and ocfps is not None:
        ocf_ratio, basis = round(ocfps / eps, 4), "每股推算"

    return {
        "period": _day(r.get("REPORT_DATE")),
        "period_label": r.get("REPORT_DATE_NAME"),
        "report_type": r.get("REPORT_TYPE"),
        "notice_date": _day(r.get("NOTICE_DATE")),
        "revenue": revenue,
        "revenue_yoy_pct": _r4(r.get("TOTALOPERATEREVETZ")),
        "net_profit": profit,
        "net_profit_yoy_pct": _r4(r.get("PARENTNETPROFITTZ")),
        "net_profit_deduct": deduct,
        "net_profit_deduct_yoy_pct": _r4(r.get("KCFJCXSYJLRTZ")),
        "roe_pct": _r4(r.get("ROEJQ")),
        "roic_pct": _r4(r.get("ROIC")),
        "gross_margin_pct": _r4(r.get("XSMLL")),
        "net_margin_pct": _r4(r.get("XSJLL")),
        "debt_ratio_pct": _r4(r.get("ZCFZL")),
        "eps": eps,
        "bps": _num(r.get("BPS")),
        "ocfps": ocfps,
        "ocf_to_profit": ocf_ratio,
        "ocf_to_profit_basis": basis,
        "profit_quality": (round(deduct / profit, 4)
                           if deduct is not None and profit not in (None, 0) else None),
        # 下面三个是「财报异常信号」的原料，只有 F10 端点有。降级源一律 None：
        # 用 0 或缺省值顶上会让质量判据把「不知道」读成「正常」。
        "sales_cash_to_revenue": _r4(r.get("XSJXLYYSR")),
        "receivable_days": _r4(r.get("YSZKZZTS")),
        "inventory_days": _r4(r.get("CHZZTS")),
        "q_revenue_yoy_pct": _r4(r.get("DJD_TOI_YOY")),
        "q_profit_yoy_pct": _r4(r.get("DJD_DPNP_YOY")),
    }


def _from_datacenter(r: dict) -> dict:
    """业绩报表 → 归一化一期。**降级口径**：没有扣非、没有负债率、没有单季同比。

    不补、不猜 —— 缺的字段就是 None，界面显示「—」，并把降级写在响应里。
    这条兜底存在的理由与日K三家一样：东财按**端点**拒绝，F10 挂了不代表
    datacenter 也挂（`emweb` 与 `datacenter-web` 是两个独立服务）。
    """
    eps = _num(r.get("BASIC_EPS"))
    ocfps = _num(r.get("MGJYXJJE"))
    label = (f"{r.get('DATAYEAR')}年{r.get('DATEMMDD')}"
             if r.get("DATAYEAR") and r.get("DATEMMDD") else r.get("DATATYPE"))
    return {
        "period": _day(r.get("REPORTDATE")),
        "period_label": label,
        "report_type": r.get("DATEMMDD"),
        "notice_date": _day(r.get("NOTICE_DATE")),
        "revenue": _num(r.get("TOTAL_OPERATE_INCOME")),
        "revenue_yoy_pct": _r4(r.get("YSTZ")),
        "net_profit": _num(r.get("PARENT_NETPROFIT")),
        "net_profit_yoy_pct": _r4(r.get("SJLTZ")),
        "net_profit_deduct": None,
        "net_profit_deduct_yoy_pct": None,
        "roe_pct": _r4(r.get("WEIGHTAVG_ROE")),
        "roic_pct": None,
        "gross_margin_pct": _r4(r.get("XSMLL")),
        "net_margin_pct": None,
        "debt_ratio_pct": None,
        "eps": eps,
        "bps": _num(r.get("BPS")),
        "ocfps": ocfps,
        "ocf_to_profit": (round(ocfps / eps, 4)
                          if ocfps is not None and eps not in (None, 0) else None),
        "ocf_to_profit_basis": ("每股推算" if ocfps is not None
                                and eps not in (None, 0) else None),
        "profit_quality": None,
        # 降级源没有这三个字段。留 None 而不是 0：质量判据据此判「该口径不适用」，
        # 补 0 会让「销售收现/营收 = 0」直接变成一条假红旗。
        "sales_cash_to_revenue": None,
        "receivable_days": None,
        "inventory_days": None,
        "q_revenue_yoy_pct": None,
        "q_profit_yoy_pct": None,
    }


def _fetch_f10(code: str, market: str) -> list[dict]:
    data = _get_json(F10_URL, {"type": 0, "code": _sym(code, market)}, "eastmoney")
    rows = data.get("data") or []
    if not rows:
        # 基金/指数没有财报。这里必须报错而不是回空列表：
        # 空列表会被界面读成「这家公司没有财务数据」，那是另一回事。
        raise SourceError("eastmoney", "该标的没有财务数据（指数/基金不适用）")
    return [_from_f10(r) for r in rows if isinstance(r, dict)]


def _fetch_datacenter(code: str, market: str, periods: int) -> list[dict]:
    data = _get_json(PERF_URL, {
        "reportName": PERF_REPORT,
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": 1,
        "pageSize": max(1, min(periods, 50)),
        "sortColumns": "REPORTDATE",
        "sortTypes": -1,
    }, "eastmoney")
    rows = _datacenter_rows(data, "eastmoney")
    if not rows:
        raise SourceError("eastmoney", "业绩报表也没有该标的的财务数据")
    return [_from_datacenter(r) for r in rows]


def fetch_indicators(code: str, market: str, periods: int = 9) -> dict:
    """单只标的的财务主要指标（新→旧）。返回 {periods, latest, source, degraded, notes}。

    F10 端点 → 业绩报表端点。两家都是东财，但**是两个独立服务**，
    同一时段一个拒连、另一个正常的情况真实发生过（与 push2 / push2his 同理）。
    """
    errors: list[str] = []
    rows: list[dict] = []
    source, degraded = "eastmoney-f10", False
    try:
        rows = _fetch_f10(code, market)[:periods]
    except SourceError as e:
        errors.append(str(e))
        try:
            rows = _fetch_datacenter(code, market, periods)[:periods]
            source, degraded = "eastmoney-datacenter", True
        except SourceError as e2:
            errors.append(str(e2))
            raise SourceError("all", "；".join(errors)) from None

    rows.sort(key=lambda p: p.get("period") or "", reverse=True)
    notes = list(NOTES)
    if degraded:
        notes.append("当前为降级口径（业绩报表）：没有扣非、资产负债率、单季同比")
    return {
        "periods": rows,
        "latest": rows[0] if rows else None,
        "source": source,
        "degraded": degraded,
        "notes": notes,
    }


_KIND_LABEL = {"etf": "场内ETF", "lof": "场内LOF", "index": "指数",
               "fund_otc": "场外基金"}


def applicable(code: str, market: str) -> tuple[bool, str]:
    """该标的是否有财报口径。指数/场内基金/场外基金一律不适用。"""
    if market == "of":
        return False, "场外基金没有财报口径"
    kind = classify_kind(code, market)
    if kind != KIND_STOCK:
        return False, f"该标的是{_KIND_LABEL.get(kind, kind)}，没有财报口径"
    return True, ""


# --------------------------------------------------------------------------
# 全市场：单期业绩快照（供选股器）
# --------------------------------------------------------------------------

#: 模块级缓存。测试必须能清掉它 —— 缓存跨用例存活会让「第二次调用不出网」
#: 这类断言在别的文件里假绿（本项目踩过模块级缓存的坑）。
_cache: dict[str, Any] = {"period": None, "at": 0.0, "data": None}


def clear_cache() -> None:
    _cache.update({"period": None, "at": 0.0, "data": None})


#: 报告期只有这四个日子，别用 date 运算去推「月末」—— 2 月与闰年会把逻辑带偏。
_Q_END = {3: "03-31", 6: "06-30", 9: "09-30", 12: "12-31"}


def _quarter_ends_back(start: str, n: int) -> list[str]:
    """从某个报告期往前数 n 个季度末（含自身，自身先归到季度末）。"""
    d = date.fromisoformat(start)
    y, m = d.year, d.month
    m = ((m - 1) // 3) * 3 + 3        # 归到 3/6/9/12
    if m > 12:
        m, y = 3, y + 1
    out = []
    for _ in range(n + 1):
        out.append(f"{y:04d}-{_Q_END[m]}")
        m -= 3
        if m <= 0:
            m += 12
            y -= 1
    return out


def _count_period(period: str) -> int:
    """该报告期在业绩报表里的披露家数。只取 1 行，靠 `count` 拿总数。"""
    data = _get_json(PERF_URL, {
        "reportName": PERF_REPORT,
        "columns": "SECURITY_CODE",
        "filter": f"(REPORTDATE='{period}')(SECURITY_TYPE_CODE in (\"058001001\"))",
        "pageNumber": 1,
        "pageSize": 1,
    }, "eastmoney")
    return int(((data.get("result") or {}).get("count")) or 0)


def _latest_max_period() -> str:
    data = _get_json(PERF_URL, {
        "reportName": PERF_REPORT,
        "columns": "REPORTDATE",
        "pageNumber": 1,
        "pageSize": 1,
        "sortColumns": "REPORTDATE",
        "sortTypes": -1,
    }, "eastmoney")
    rows = _datacenter_rows(data, "eastmoney")
    if not rows:
        raise SourceError("eastmoney", "业绩报表没有可用报告期")
    return _day(rows[0].get("REPORTDATE")) or ""


def pick_period() -> str:
    """挑一个**已基本披露完**的报告期。

    为什么不直接用「最新报告期」：4 月 1 日源里就会出现 3-31 这个报告期，
    但那时只有十几家公司交了季报。拿它当筛选取数，等于把「还没披露」
    判成「财务不达标」—— 5700 只票里筛出 12 只，用户会以为策略很严。
    所以往前退，直到某期披露家数过门槛；都不过就取家数最多的那期。
    """
    start = _latest_max_period()
    if not start:
        raise SourceError("eastmoney", "业绩报表没有可用报告期")
    best, best_n = start, -1
    for p in _quarter_ends_back(start, 3):
        n = _count_period(p)
        if n > best_n:
            best, best_n = p, n
        if n >= MIN_COVERAGE:
            return p
    return best


def _perf_row(r: dict) -> dict:
    return {
        "name": r.get("SECURITY_NAME_ABBR"),
        "period": _day(r.get("REPORTDATE")),
        "revenue": _num(r.get("TOTAL_OPERATE_INCOME")),
        "revenue_yoy_pct": _r4(r.get("YSTZ")),
        "net_profit": _num(r.get("PARENT_NETPROFIT")),
        "net_profit_yoy_pct": _r4(r.get("SJLTZ")),
        "roe_pct": _r4(r.get("WEIGHTAVG_ROE")),
        "gross_margin_pct": _r4(r.get("XSMLL")),
    }


def fetch_performance_snapshot(period: str | None = None,
                               refresh: bool = False) -> dict:
    """单期全市场业绩。用于选股器的基本面筛选。

    翻页是必需的：`pageSize` 实测硬上限 500，5843 只 A 股要 12 页。
    不翻页就只是「代码最小的 500 只」。
    """
    if (not refresh and _cache["data"]
            and period in (None, _cache["period"])
            and time.time() - _cache["at"] < CACHE_TTL):
        return _cache["data"]

    t0 = time.time()
    per = period or pick_period()
    rows: dict[str, dict] = {}
    pages = 1
    total = None
    for page in range(1, MAX_PAGES + 1):
        data = _get_json(PERF_URL, {
            "reportName": PERF_REPORT,
            "columns": ("SECURITY_CODE,SECURITY_NAME_ABBR,REPORTDATE,"
                        "TOTAL_OPERATE_INCOME,YSTZ,PARENT_NETPROFIT,SJLTZ,"
                        "WEIGHTAVG_ROE,XSMLL"),
            "filter": f"(REPORTDATE='{per}')(SECURITY_TYPE_CODE in (\"058001001\"))",
            "pageNumber": page,
            "pageSize": PAGE_SIZE,
            "sortColumns": "SECURITY_CODE",
            "sortTypes": 1,
        }, "eastmoney")
        res = data.get("result") or {}
        if page == 1:
            total = res.get("count")
            pages = int(res.get("pages") or 1)
        batch = res.get("data") or []
        for x in batch:
            code = x.get("SECURITY_CODE")
            if code:
                rows[str(code)] = _perf_row(x)
        if page >= pages or not batch:
            break

    if not rows:
        raise SourceError("eastmoney", f"业绩报表 {per} 没有返回任何公司")

    out = {
        "period": per,
        "rows": rows,
        "fetched": len(rows),
        "total": total,
        "pages": pages,
        "pages_fetched": min(pages, MAX_PAGES),
        "truncated": pages > MAX_PAGES,
        "source": "eastmoney-datacenter",
        "elapsed_ms": round((time.time() - t0) * 1000),
    }
    _cache.update({"period": per, "at": time.time(), "data": out})
    return out


#: 挂到全市场快照行上的字段。键名与 `PERIOD_KEYS` 一致，避免两套叫法。
ATTACH_FIELDS = ("roe_pct", "revenue_yoy_pct", "net_profit_yoy_pct",
                 "gross_margin_pct")


def attach(stock_rows: list[dict], perf: dict) -> int:
    """把财务字段挂到快照行上；返回挂上的只数。

    没挂上的（未披露该期）一律置 None —— **不补 0**。0 会被下游当成
    「ROE 恰好为零」，而真实含义是「这一期还没交卷」。
    """
    hit = 0
    by_code = perf.get("rows") or {}
    for r in stock_rows:
        f = by_code.get(str(r.get("code") or ""))
        if f:
            for k in ATTACH_FIELDS:
                r[k] = f.get(k)
            hit += 1
        else:
            for k in ATTACH_FIELDS:
                r[k] = None
    return hit


# --------------------------------------------------------------------------
# 业绩预告 / 业绩快报
# --------------------------------------------------------------------------
#
# 两条报表的口径**根本不同**，混成一张表就是误导：
# - 预告（`RPT_PUBLIC_OP_NEWPREDICT`）是**区间估计**，可能只预告净利或只预告营收，
#   还带一句变动原因；它回答「公司自己说这期大概赚多少」。
# - 快报（`RPT_FCI_PERFORMANCEE`）是**已披露的实际值**（未经审计），
#   有营收、净利、同比、EPS；它回答「公司已经报了，但还没审计」。
# 预告的下限不是已实现利润，快报也不是审计后的年报 —— 两个"不是"都写在响应里。
FORECAST_REPORT = "RPT_PUBLIC_OP_NEWPREDICT"
EXPRESS_REPORT = "RPT_FCI_PERFORMANCEE"

#: 预告类型里哪些是「坏消息」。界面据此上色，不用前端再写一份字典。
BAD_FORECAST_TYPES = ("预减", "略减", "首亏", "续亏", "增亏")


def _dc_rows(report: str, code: str, sort_col: str, size: int) -> list[dict]:
    data = _get_json(PERF_URL, {
        "reportName": report,
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": 1,
        "pageSize": max(1, min(size, 50)),
        "sortColumns": sort_col,
        "sortTypes": -1,
        "source": "WEB",
        "client": "WEB",
    }, "eastmoney_datacenter")
    # 空集与真故障必须分开：源对「从未发过预告」的公司回
    # `success=false` + `返回数据为空`，对报表名写错也回 `success=false`。
    return _datacenter_rows(data, "eastmoney_datacenter")


def _forecast_row(r: dict) -> dict:
    lo, hi = _num(r.get("PREDICT_AMT_LOWER")), _num(r.get("PREDICT_AMT_UPPER"))
    return {
        "period": _day(r.get("REPORT_DATE")),
        "notice_date": _day(r.get("NOTICE_DATE")),
        "type": r.get("PREDICT_TYPE"),
        "bad": (r.get("PREDICT_TYPE") in BAD_FORECAST_TYPES),
        "subject": r.get("PREDICT_FINANCE"),
        "amount_lower": lo,
        "amount_upper": hi,
        # 同比变动幅度：源里就是百分数（15.44 即 +15.44%），不再乘 100。
        "yoy_lower_pct": _r4(r.get("ADD_AMP_LOWER")),
        "yoy_upper_pct": _r4(r.get("ADD_AMP_UPPER")),
        "prev_year": _num(r.get("PREYEAR_SAME_PERIOD")),
        "content": (r.get("PREDICT_CONTENT") or "").strip() or None,
        "reason": (r.get("CHANGE_REASON_EXPLAIN") or "").strip() or None,
        "is_latest": r.get("IS_LATEST") == "T",
    }


def _express_row(r: dict) -> dict:
    return {
        "period": _day(r.get("REPORT_DATE")),
        "notice_date": _day(r.get("NOTICE_DATE")),
        "revenue": _num(r.get("TOTAL_OPERATE_INCOME")),
        "revenue_yoy_pct": _r4(r.get("YSTZ")),
        "net_profit": _num(r.get("PARENT_NETPROFIT")),
        "net_profit_yoy_pct": _r4(r.get("JLRTBZCL")),
        "eps": _num(r.get("BASIC_EPS")),
        "bps": _num(r.get("PARENT_BVPS")),
        "roe_pct": _r4(r.get("WEIGHTAVG_ROE")),
        "q_revenue_yoy_pct": _r4(r.get("DJDYSHZ")),
        "q_profit_yoy_pct": _r4(r.get("DJDJLHZ")),
    }


def performance_forecast(code: str, market: str, limit: int = 8) -> dict:
    """业绩预告 + 业绩快报。两块**各自容错**：一条挂了另一条照常给。"""
    ok, why = applicable(code, market)
    if not ok:
        return {"code": code, "market": market, "applicable": False, "reason": why,
                "forecasts": [], "expresses": [], "errors": []}

    errors: list[str] = []
    forecasts: list[dict] = []
    expresses: list[dict] = []
    try:
        forecasts = [_forecast_row(r) for r in _dc_rows(FORECAST_REPORT, code,
                                                       "NOTICE_DATE", limit)]
    except SourceError as e:
        errors.append(f"业绩预告：{e}")
    try:
        expresses = [_express_row(r) for r in _dc_rows(EXPRESS_REPORT, code,
                                                      "REPORT_DATE", limit)]
    except SourceError as e:
        errors.append(f"业绩快报：{e}")
    if errors and len(errors) == 2:
        raise SourceError("all", "；".join(errors))

    # 同一报告期既有预告又有快报 ⇒ 预告已经被实际值兑现，界面要标出来：
    # 不标的话用户会以为那还是"未来"，而公司其实早就报了。
    done = {e["period"] for e in expresses if e["period"]}
    for f in forecasts:
        f["express_available"] = f["period"] in done

    return {
        "code": code, "market": market, "applicable": True, "reason": None,
        "forecasts": forecasts,
        "expresses": expresses,
        "latest_forecast": forecasts[0] if forecasts else None,
        "latest_express": expresses[0] if expresses else None,
        "source": "eastmoney_datacenter",
        "errors": errors,
        "notes": [
            "预告是公司给出的区间估计，不是已实现利润",
            "快报是已披露的未审计实际值，与审计后的年报可能有差异",
            "报告期为年初至今累计",
        ],
    }
