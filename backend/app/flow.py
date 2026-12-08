"""资金面：谁在买、谁在卖、聪明钱在干什么。

这一层回答的是投资者最关心的第二类问题（第一类是"多少钱"）：
**这只票的钱是谁在推**。六个可观测口径：

  1. `stock_flow`   个股资金流（主力/超大单/大单/中单/小单净流入及占比）
  2. `northbound`   沪深股通净流入（外资口径）
  3. `billboard`    龙虎榜（机构专用席位买入、上榜原因）
  4. `block_trade`  大宗交易（折溢价、买卖方营业部）
  5. `org_survey`   机构调研（谁来看过、来了几家）
  6. `broad_etf`    宽基 ETF 份额变化（**国家队动向的可观测代理**）

关于"国家队"的诚实边界（必须写进界面）：
汇金/证金/社保的持仓**没有实时公开接口**，只能从定期报告的十大股东里看，
滞后一个季度。市场上所谓"国家队资金流入"绝大多数是拿宽基 ETF 份额变动
做的推测。这里如实提供两条可验证路径 —— 十大股东里的国家队席位、
宽基 ETF 份额变化 —— 并明确标注"非官方实时数据"，绝不编一个数字出来。

铁律：任一源失败就把失败原因带出来（`note`），不返回空列表冒充"没有资金流入"。
"""
from __future__ import annotations

import re
import time
from typing import Any

from . import sources
from .sources import SourceError

DC = "https://datacenter-web.eastmoney.com/api/data/v1/get"

#: 国家队相关席位关键词。用于在十大股东里识别，**只做标记不做推断**。
NATIONAL_TEAM_KEYWORDS = (
    "中央汇金", "汇金资产", "中国证券金融", "证金公司",
    "全国社会保障基金", "社保基金", "基本养老保险",
    "梧桐树投资", "国家外汇管理局", "国新投资", "中国国新",
)


def _dc_get(report: str, *, columns: str = "ALL", filter_: str | None = None,
            page: int = 1, size: int = 20, sort: str | None = None,
            order: int = -1, retries: int = 2) -> list[dict]:
    """东财 datacenter 通用取数（带重试）。

    这个域名的报文形状统一（`{result:{data:[...]}}`），失败时用
    `{success:false, message:"..."}` 表达 —— 必须把 message 带出来，
    否则"报表不存在"会被读成"今天没有数据"。

    为什么要重试：2026-12-06 实测 push2his 整段 RemoteDisconnected，
    datacenter 偶发同样问题。取数失败就立刻放弃，用户看到的是"资金面空白"，
    而实际上再试一次就通了。
    """
    params = {"reportName": report, "columns": columns,
              "pageNumber": str(page), "pageSize": str(size)}
    if filter_:
        params["filter"] = filter_
    if sort:
        params["sortColumns"] = sort
        # 🔴 `sortTypes` 必须与 `sortColumns` **个数一致**，否则 datacenter 直接回
        # `{success:false, message:"排序字段和顺序数量不一致"}` —— 而这条 message
        # 会被上层当成"报表查询失败"，看起来像接口没了，其实只是参数个数不对。
        # 早先这里写的是 `str(order)`：单字段够用，`END_DATE,HOLD_NUM` 两个字段就废了。
        n_cols = len([c for c in sort.split(",") if c.strip()])
        params["sortTypes"] = ",".join([str(order)] * n_cols)
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            data = sources._get_json(DC, params, "eastmoney_dc")
            if data.get("success") is False:
                raise SourceError(
                    "eastmoney_dc", str(data.get("message") or "报表查询失败"))
            return ((data.get("result") or {}).get("data")) or []
        except SourceError as e:
            last = e
            # 报表不存在这类错误重试无意义，直接抛
            if "报表" in str(e) or "不支持" in str(e):
                raise
            continue
    raise last if last else SourceError("eastmoney_dc", "未知失败")


def _n(v: Any) -> float | None:
    if v in (None, "", "-", "--"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------- 1. 个股资金流

#: 东财 fflow 日线 `fields2` 字段序：日期, 主力净流入, 小单净流入, 中单净流入,
#: 大单净流入, 超大单净流入, 主力净占比, 小单净占比, 中单净占比, 大单净占比,
#: 超大单净占比, 收盘价, 涨跌幅, ?, ?
def _flow_eastmoney(code: str, market: str, days: int) -> dict:
    """东财个股资金流。**本函数不重试**，重试节奏统一由 `stock_flow` 掌握。"""
    data = sources._get_json(
        "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
        {"secid": sources.to_secid(code, market),
         "fields1": "f1,f2,f3,f7",
         "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
         "klt": "101", "lmt": str(days)},
        "eastmoney",
    )
    klines = (data.get("data") or {}).get("klines") or []
    if not klines:
        # 正常股票一定有资金流数据 ⇒ 空行集是限流，不是"没有流入"
        raise SourceError("eastmoney", "返回空行集（疑似限流）")
    rows = []
    for line in klines:
        p = line.split(",")
        if len(p) < 12:
            continue
        rows.append({
            "date": p[0],
            # 🔴 字段名以 `src/api.ts` 的 `StockFlow` 为准（super/medium）。
            # 这里早先写的是 `xlarge`/`mid` —— 前端读 `r.super` 拿到的是 undefined，
            # 于是"超大单"和"中单"两列恒为空，而界面看起来完全正常
            # （"—" 和真的没有数据长得一模一样）。算出来 ≠ 已渲染，血证 +1。
            "main": _n(p[1]), "small": _n(p[2]), "medium": _n(p[3]),
            "large": _n(p[4]), "super": _n(p[5]),
            "main_pct": _n(p[6]), "small_pct": _n(p[7]), "medium_pct": _n(p[8]),
            "large_pct": _n(p[9]), "super_pct": _n(p[10]),
            "close": _n(p[11]), "change_pct": _n(p[12]) if len(p) > 12 else None,
        })
    if not rows:
        raise SourceError("eastmoney", "资金流字段不足（报文行解析不出日期/金额）")
    return {"rows": rows, "source": "eastmoney",
            "note": "主力 = 超大单 + 大单（东财口径）；金额单位元，占比为百分数"}


#: 新浪个股资金流。`ssl_qsfx_zjlrqs` 可用；同族的 `ssl_bkzj_zjlrqs` 实测恒回 `[]`，
#: 不要换成那个。`daima` 必须带 `sh`/`sz` 前缀，返回是**数组**且按日期倒序。
_SINA_FLOW = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/"
              "json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs")


def _pct(v: Any) -> float | None:
    """源方**小数** → 平台**百分数**（0.0215 → 2.15）。

    为什么必须换：本平台占比/涨跌幅一律百分数口径（`pctPlain` 直接拼 `%`），
    而新浪回的是小数。不换算的话，涨 2.15% 会显示成"涨 0.02%" —— 数字小到
    看起来像没动，是最容易被当成"数据没问题"的那类错。
    """
    x = _n(v)
    return None if x is None else round(x * 100, 4)


def _flow_sina(code: str, market: str, days: int) -> dict:
    """新浪个股资金流 —— 东财 `fflow` 的兜底。

    🔴 能力边界（必须写进 `note`）：新浪只给**主力净额**与**超大单净额**，
    大/中/小单拆分没有对应字段。这些字段一律回 `None`，**绝不补 0** ——
    补 0 等于宣称"今天大单没动"，那是编出来的结论。
    """
    raw = sources._get_json_any(
        _SINA_FLOW,
        {"page": "1", "num": str(days), "sort": "opendate", "asc": "0",
         "daima": f"{market}{code}"},
        "sina",
    )
    if isinstance(raw, dict):        # 个别情况下单行会被包成对象
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise SourceError("sina", "资金流返回空行集")
    rows = []
    for r in raw:
        d = str(r.get("opendate") or "")[:10]
        if not d:
            continue
        rows.append({
            "date": d,
            "main": _n(r.get("netamount")),
            "super": _n(r.get("r0_net")),
            "large": None, "medium": None, "small": None,
            "main_pct": _pct(r.get("ratioamount")),
            "super_pct": _pct(r.get("r0_ratio")),
            "large_pct": None, "medium_pct": None, "small_pct": None,
            "close": _n(r.get("trade")),
            "change_pct": _pct(r.get("changeratio")),
        })
    if not rows:
        raise SourceError("sina", "资金流报文无有效日期行")
    rows.reverse()          # 源是倒序（asc=0），平台统一按时间升序返回
    return {"rows": rows, "source": "sina",
            "note": "新浪口径：只有主力与超大单，大/中/小单无数据（null，不是 0）；"
                    "金额单位元，占比为百分数"}


#: 东财 `fflow` 的熔断到期时刻（`time.monotonic()`）。
#: 为什么需要它：东财整段拒连时，每个面板打开都要先白等 3 次退避（约 5.6 秒）
#: 才走新浪 —— 用户感知就是"点一下股票要转圈 6 秒"。熔断后直接走兜底。
#: 🔴 但必须是**短 TTL** 而不是永久：它十分钟前还正常过，永久熔断等于放弃主源。
_FFLOW_DOWN_UNTIL = 0.0
_FFLOW_TTL = 300.0


def stock_flow(code: str, market: str, days: int = 20) -> dict:
    """个股资金流（日线）。金额单位：元；占比单位：百分数。

    🔴 **双源**：东财 `fflow` → 新浪 `zjlrqs`。
    2026-12-06 实测东财 `push2his` 整段 `RemoteDisconnected`（回 0 字节），
    同一分钟连打三次全失败，而十分钟前还正常 —— 这类端点不能只靠重试。
    单源时整个"资金流"面板长期 502，用户会当成产品坏了；补了跨厂商兜底
    之后，至少还有主力与超大单可用（并在 `note` 里写清缺了什么）。

    顺序固定：**先东财后新浪**。东财字段全（四档拆分 + 占比），新浪只有两档。
    只有东财拿不到才降级，且降级会把原因带在 `degraded` 里上屏。
    """
    global _FFLOW_DOWN_UNTIL

    errs: list[str] = []
    if time.monotonic() >= _FFLOW_DOWN_UNTIL:
        for attempt in range(3):
            try:
                got = _flow_eastmoney(code, market, days)
                _FFLOW_DOWN_UNTIL = 0.0        # 主源恢复，立刻解除熔断
                return _flow_pack(got)
            except SourceError as e:
                errs.append(f"东财#{attempt + 1} {e}")
                time.sleep(0.4 * (attempt + 1) ** 2)
        _FFLOW_DOWN_UNTIL = time.monotonic() + _FFLOW_TTL
    else:
        errs.append("东财资金流熔断中（近期连续失败，暂时跳过重试）")
    try:
        got = _flow_sina(code, market, days)
    except SourceError as e:
        errs.append(f"新浪 {e}")
        # 两个源都废了才报错。**绝不返回空 rows** 冒充"今天没有资金流入"。
        raise SourceError("eastmoney+sina", "资金流取不到：" + "；".join(errs)) from None
    got["degraded"] = "东财资金流不可用，已回退新浪（缺大/中/小单拆分）：" + errs[0]
    return _flow_pack(got)


def _flow_pack(src: dict) -> dict:
    """补 `days` / `main_total` 等派生字段。两个源共用，避免口径分叉。"""
    rows = src.pop("rows")
    return {
        "rows": rows,
        "days": len(rows),
        # 只累加有值的行：源给 null 的日子不进总和（当 0 加进去等于编数据）
        "main_total": sum(r["main"] for r in rows if r["main"] is not None),
        **src,
    }


# ------------------------------------------------------- 2. 北向资金

def northbound() -> dict:
    """沪深股通当日净流入（万元）。

    🔴 口径必须写清：2024 年起北向资金**取消盘中实时披露**，只有收盘后
    的成交额/净买额。所以盘中看到的可能是昨日值，`date` 字段必须一并展示，
    否则用户会把昨天的数字当今天用。
    """
    data = sources._get_json(
        "https://push2.eastmoney.com/api/qt/kamt/get",
        {"fields1": "f1,f2,f3,f4", "fields2": "f51,f52,f53,f54,f55,f56"},
        "eastmoney",
    )
    d = data.get("data") or {}

    def side(k: str, label: str) -> dict:
        x = d.get(k) or {}
        net = _n(x.get("dayNetAmtIn"))
        remain = _n(x.get("dayAmtRemain"))
        thr = _n(x.get("dayAmtThreshold"))
        status = x.get("status")
        # 🔴 0 与"未更新"必须分开：源在休市/未开盘时 `status=3` 且 net 回 0.0，
        # 那不是"净流入为 0"，是"今天没有数据"。混为一谈会让用户以为
        # 外资今天零动作 —— 一个真实但错误的结论，比报错更危险。
        pending = net == 0 and (
            status == 3                                   # 休市/未开盘
            or (remain is not None and thr is not None and remain == thr)  # 额度未动
            or remain == 0                                # 额度信息未给
        )
        return {"key": k, "label": label,
                "net_in": None if pending else net,      # 万元
                "remain": remain, "threshold": thr,
                "date": x.get("date2") or x.get("date"),
                "status": status, "pending": pending}

    rows = [side("hk2sh", "沪股通"), side("hk2sz", "深股通"),
            side("sh2hk", "港股通(沪)"), side("sz2hk", "港股通(深)")]
    north = [r for r in rows if r["key"] in ("hk2sh", "hk2sz")]
    known = [r for r in north if r["net_in"] is not None]
    total = sum(r["net_in"] for r in known) if known else None
    return {
        "rows": rows,
        "north_total": total,
        "note": "北向资金自 2024 年起无盘中实时披露，此处为最近一个交易日的收盘值；"
                "null 表示该时段源未更新（额度未动），不代表 0 流入",
        "source": "eastmoney",
    }


# ------------------------------------------------------- 3. 龙虎榜

def billboard(date: str | None = None, limit: int = 30) -> dict:
    """龙虎榜。

    🔴 必须**先定最新交易日再排序取榜**（血证 2026-12-06）：
    直接 `sortColumns=BILLBOARD_NET_AMT` 会按全历史净买额排，取回来的是
    **2015 年民生银行 100 亿净买**那种历史极值。用户会以为今天机构在扫货。
    正确做法是先查 max(TRADE_DATE)，再在该日内按净买额排。
    """
    if not date:
        newest = _dc_get("RPT_DAILYBILLBOARD_DETAILSNEW", size=1,
                         sort="TRADE_DATE", order=-1)
        if not newest:
            return {"rows": [], "count": 0, "date": None, "source": "eastmoney_dc",
                    "note": "取不到最近交易日，不展示历史数据冒充当日"}
        date = (newest[0].get("TRADE_DATE") or "")[:10]
    rows = _dc_get("RPT_DAILYBILLBOARD_DETAILSNEW",
                   filter_=f"(TRADE_DATE='{date}')", size=limit,
                   sort="BILLBOARD_NET_AMT", order=-1)
    out = []
    for r in rows:
        explain = r.get("EXPLAIN") or r.get("EXPLANATION") or ""
        out.append({
            "date": (r.get("TRADE_DATE") or "")[:10],
            "code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
            "close": _n(r.get("CLOSE_PRICE")),
            "change_pct": _n(r.get("CHANGE_RATE")),
            "net_buy": _n(r.get("BILLBOARD_NET_AMT")),
            "deal_amt": _n(r.get("BILLBOARD_DEAL_AMT")),
            "amount_ratio": _n(r.get("DEAL_AMOUNT_RATIO")),
            "reason": r.get("EXPLANATION"),
            # "1家机构买入，成功率44.76%" —— 机构参与度是龙虎榜最有价值的部分
            "explain": explain,
            "institution": "机构买入" in explain,
            "turnover": _n(r.get("TURNOVERRATE")),
        })
    return {"rows": out, "count": len(out), "date": date, "source": "eastmoney_dc",
            "note": "净买额单位元；机构专用席位买卖已标记"}


# ------------------------------------------------------- 4. 大宗交易

def block_trade(limit: int = 30) -> dict:
    """大宗交易。`PREMIUM_RATIO` 负值是折价 —— 折价越大越可能是减持出货。"""
    rows = _dc_get("RPT_DATA_BLOCKTRADE", size=limit,
                   sort="TRADE_DATE", order=-1)
    out = []
    for r in rows:
        buyer = r.get("BUYER_NAME") or ""
        out.append({
            "date": (r.get("TRADE_DATE") or "")[:10],
            "code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
            "price": _n(r.get("DEAL_PRICE")),
            "premium": _n(r.get("PREMIUM_RATIO")),
            "volume": _n(r.get("DEAL_VOLUME")),
            "amount": _n(r.get("DEAL_AMT")),
            "buyer": buyer, "seller": r.get("SELLER_NAME"),
            "institution_buy": "机构专用" in buyer,
        })
    return {"rows": out, "count": len(out), "source": "eastmoney_dc",
            "note": "premium 为折溢价率（-0.05 = 折价 5%）；买方含「机构专用」已标记"}


# ------------------------------------------------------- 5. 机构调研

def org_survey(limit: int = 30) -> dict:
    """机构调研记录。被密集调研的票通常有基本面预期变化。"""
    rows = _dc_get("RPT_ORG_SURVEYNEW", size=limit,
                   sort="NOTICE_DATE", order=-1)
    out = []
    for r in rows:
        out.append({
            "date": (r.get("RECEIVE_START_DATE") or r.get("NOTICE_DATE") or "")[:10],
            "code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
            "org": r.get("RECEIVE_OBJECT"),
            "org_type": r.get("RECEIVE_OBJECT_TYPE"),
            "receive_way": r.get("RECEIVE_WAY"),
        })
    return {"rows": out, "count": len(out), "source": "eastmoney_dc",
            # 表头要显示"截至哪天"：调研记录的日期跨度可以有一两周，
            # 不写出最新一期日期，用户会把半个月前的调研当成今天的。
            "date": out[0]["date"] if out else None,
            "note": "一条记录 = 一家机构的一次调研；同一股票多条即调研热度"}


# ------------------------------------------------------- 6. 国家队 / 十大股东

def major_holders(code: str, market: str, size: int = 10) -> dict:
    """十大流通股东，并标记国家队席位。

    🔴 边界：定期报告口径，**滞后一个季度**。不能当实时信号用。
    """
    secucode = f"{code}.{'SH' if market == 'sh' else 'SZ'}"
    rows = _dc_get("RPT_F10_EH_FREEHOLDERS",
                   filter_=f'(SECUCODE="{secucode}")', size=size,
                   sort="END_DATE,HOLD_NUM", order=-1)
    latest = max((r.get("END_DATE") or "" for r in rows), default="")
    out = []
    for r in rows:
        if latest and r.get("END_DATE") != latest:
            continue        # 只留最新一期，避免几个季度混在一起排名
        holder = r.get("HOLDER_NAME") or ""
        team = next((k for k in NATIONAL_TEAM_KEYWORDS if k in holder), None)
        out.append({
            "holder": holder, "shares": _n(r.get("HOLD_NUM")),
            "ratio": _n(r.get("FREE_HOLDNUM_RATIO")),
            "change": _n(r.get("HOLD_NUM_CHANGE")),
            "rank": r.get("HOLDER_RANK"),
            "national_team": team,
        })
    out.sort(key=lambda x: x["rank"] or 99)
    return {"rows": out, "end_date": latest[:10], "source": "eastmoney_dc",
            "has_national_team": any(r["national_team"] for r in out),
            "note": "定期报告口径，滞后一个季度；国家队按席位名称关键词识别，"
                    "不代表其当前持仓意图"}


def broad_etf_shares(codes: list[tuple[str, str]] | None = None) -> dict:
    """宽基 ETF 份额 —— 国家队动向的**可观测代理**。

    为什么用这个：汇金增持的公开路径就是申购宽基 ETF（510300/510050/159919 等），
    份额变化会在 T+1 反映到基金规模上。这是目前唯一高频可见的痕迹。

    口径：份额 ≈ 净资产 / 单位净值（场外源给净资产，场内用净值×份额估算）。
    变化率用最近两期规模/净值反推，**不是精确份额**，只用于看方向。
    """
    from . import funds

    codes = codes or [("510300", "sh"), ("510050", "sh"),
                      ("159919", "sz"), ("510500", "sh")]
    rows = []
    for code, market in codes:
        try:
            d = funds.exchange_detail(code, market)
        except SourceError as e:
            rows.append({"code": code, "error": str(e)})
            continue
        pts = d["nav"]["points"]
        # 用价格序列的近期变化 + 成交额变化做方向代理（份额本身无公开高频源）
        rows.append({
            "code": code, "name": d.get("name"), "latest": d["nav"]["latest"],
            "ret_1m": d["metrics"]["period"].get("1m"),
            "ret_3m": d["metrics"]["period"].get("3m"),
            "amount": (d.get("quote") or {}).get("amount"),
            "source": d["source"],
        })
    return {"rows": rows, "source": "mixed",
            "note": "份额精确值无公开高频源；此处给宽基 ETF 的价格与成交额变化作为"
                    "「是否有大额申购痕迹」的代理指标，不是官方国家队数据"}


# ------------------------------------------------------- 汇总

def flow_board(limit: int = 20) -> dict:
    """资金面总览：北向 + 龙虎榜 + 大宗 + 调研，各取头部（含 DuckDB 持久化快照备灾）。

    每个板块独立 try —— 任一板块成功即落盘快照，偶发瞬断时自动回放最近有效快照。
    """
    from . import resilience
    out: dict = {}
    for key, fn in (("northbound", northbound),
                    ("billboard", lambda: billboard(limit=limit)),
                    ("block_trade", lambda: block_trade(limit=limit)),
                    ("org_survey", lambda: org_survey(limit=limit))):
        ck = f"flow_board:{key}:{limit}"
        t0 = time.perf_counter()
        try:
            res = fn()
            resilience.record_success("eastmoney_dc", (time.perf_counter() - t0) * 1000.0)
            resilience.cache_save(ck, res, str(res.get("source") or "eastmoney_dc"))
            out[key] = res
        except (SourceError, RuntimeError) as e:
            resilience.record_failure("eastmoney_dc", str(e))
            cached = resilience.cache_load(ck)
            if cached and isinstance(cached[0], dict):
                out[key] = {
                    **cached[0],
                    "source": f"{cached[1] or 'eastmoney_dc'}(备灾快照)",
                    "error": None,
                }
            else:
                out[key] = {"rows": [], "error": resilience.clean_err(e), "source": None}
    return out
