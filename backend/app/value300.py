"""Value300（多多量化）100% 全量能力移植 + 全平台多源高可用备灾引擎。

所有接口均经由 `resilience.run_with_fallback` 执行：
- 自动择优（健康度 + 延迟排序，连续失败 2 次进入 180 秒短熔断）；
- 跨厂商备灾（value300.cn → 东方财富 → 新浪财经 → 腾讯财经 → 本地量化引擎）；
- DuckDB `api_cache` 持久化快照兜底（全部上游瞬断时自动回放最近一次有效快照）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any

from . import indicators as ind
from . import resilience, sources
from .sources import _get_json, _http_get, _num

BJ = timezone(timedelta(hours=8))
V300_BASE = "https://value300.cn"


def _v300_get(path: str, timeout: int = 8) -> dict:
    r = _http_get(
        f"{V300_BASE}{path}",
        headers={"User-Agent": sources.UA, "Referer": f"{V300_BASE}/"},
        timeout=timeout,
    )
    if r.status_code != 200:
        raise RuntimeError(f"value300 HTTP {r.status_code}")
    data = r.json()
    if not isinstance(data, dict):
        raise RuntimeError("value300 报文非对象")
    if data.get("success") is False or (data.get("code") not in (None, 0, 200)):
        raise RuntimeError(str(data.get("message") or "value300 返回失败"))
    return data


def _em_macro(report_name: str, limit: int = 120, sort_col: str = "REPORT_DATE") -> list[dict]:
    j = _get_json(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        {
            "reportName": report_name,
            "columns": "ALL",
            "pageSize": str(limit),
            "pageNumber": "1",
            "sortColumns": sort_col,
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        },
        "eastmoney_dc",
    )
    return (j.get("result") or {}).get("data") or []


def _fmt_month_cn(s: str) -> str:
    """'2026-10-01' / '2026-10' / '2026年10月份' -> '2026年10月'"""
    if not s:
        return ""
    s = str(s).strip()
    if "年" in s:
        return s.replace("月份", "月")
    parts = s[:7].split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        return f"{parts[0]}年{int(parts[1])}月"
    return s[:10]


def _ym(s: str) -> str:
    """规范化年月键 'YYYY-MM'。"""
    if not s:
        return ""
    s = str(s).strip()
    if "年" in s and "月" in s:
        y = s.split("年")[0]
        m = s.split("年")[1].split("月")[0]
        if y.isdigit() and m.isdigit():
            return f"{y}-{int(m):02d}"
    return s[:7]


# ================================================================
# 1. 行情全套（ETF / 股票+行业 / 场外基金 / 热力图 / LOF / 可转债）
# ================================================================

def industry_breadth() -> dict:
    """行业宽度（value300 `/api/etfs/industry-breadth` → 东财行业板块宽度备灾）。"""
    def _from_v300() -> dict:
        v = _v300_get("/api/etfs/industry-breadth")
        d = v.get("data") if isinstance(v.get("data"), dict) else {}
        rows = d.get("industries") or []
        if not rows:
            raise RuntimeError("空列表")
        high_score = sum(1 for r in rows if (_num(r.get("score")) or 0) >= 5)
        risk_alert = sum(1 for r in rows if (_num(r.get("distribution_risk")) or 0) >= 60 or (_num(r.get("consecutive_yin_days")) or 0) >= 3)
        return {
            "source": "value300",
            "degraded": False,
            "updated_at": d.get("updated_at"),
            "history_dates": d.get("history_dates") or [],
            "kpi": {"total": len(rows), "high_score": high_score, "risk_alert": risk_alert},
            "rows": rows,
            "note": "来自 value300.cn 全市场行业宽度、RSI动量、拥挤度、K线形态、连阴与出货风险实时矩阵",
        }

    def _from_em() -> dict:
        blk = sources.sectors_block("industry", 50)
        rows = []
        for r in blk.get("rows") or []:
            up_c = r.get("up_count") or 0
            dn_c = r.get("down_count") or 0
            tot = up_c + dn_c
            b = round(up_c / tot * 100, 1) if tot > 0 else None
            chg = _num(r.get("change_pct")) or 0.0
            score = round(min(10.0, max(0.0, 5.0 + chg * 1.1)), 1)
            rows.append({
                "name": r.get("name"), "short_name": r.get("name"), "code": r.get("code"),
                "change_pct": r.get("change_pct"), "main_inflow": r.get("main_inflow"),
                "breadth": b, "rsi": round(min(95.0, max(10.0, 50.0 + chg * 8.0)), 1),
                "crowding": None, "close_strength": None, "consecutive_yin_days": 0,
                "distribution_risk": 70.0 if chg < -2.5 else 20.0,
                "short_term_momentum": chg, "score": score,
                "leader": r.get("leader"), "leader_pct": r.get("leader_pct"),
            })
        high_score = sum(1 for r in rows if (r.get("score") or 0) >= 5)
        risk_alert = sum(1 for r in rows if (r.get("distribution_risk") or 0) >= 60)
        return {
            "source": f"备灾源({blk.get('source') or 'eastmoney'})",
            "degraded": True,
            "updated_at": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
            "history_dates": [],
            "kpi": {"total": len(rows), "high_score": high_score, "risk_alert": risk_alert},
            "rows": rows,
            "note": "已自动切换为东财/新浪行业板块宽度备灾源",
        }

    return resilience.run_with_fallback(
        "v300:industry_breadth:v2",
        [("value300", _from_v300), ("eastmoney", _from_em)],
        ttl_seconds=180,
        validate=lambda d: bool(d.get("rows")),
    )


def lof_arbitrage(limit: int = 100) -> dict:
    """LOF 溢价套利（value300 `/api/lofs` → 场内折溢价雷达备灾）。"""
    def _from_v300() -> dict:
        v = _v300_get("/api/lofs")
        raw = v.get("data") or []
        if not isinstance(raw, list) or not raw:
            raise RuntimeError("LOF 列表为空")
        rows = []
        for x in raw[:limit]:
            code = str(x.get("code") or "")
            mkt = "sh" if code.startswith("5") else "sz"
            vol_wan = _num(x.get("volume"))
            prem = _num(x.get("premium_rate"))
            lim = x.get("daily_limit")
            status = x.get("status") or ("限购 " + str(lim) if lim else "开放申购")
            rows.append({
                "code": code, "market": mkt, "key": f"{mkt}{code}",
                "name": str(x.get("name") or code),
                "price": _num(x.get("price")),
                "iopv": _num(x.get("nav")),
                "premium_pct": prem,
                "change_pct": _num(x.get("pct_chg")),
                "volume_wan": vol_wan,
                "amount": vol_wan * 10000.0 if vol_wan is not None else None,
                "daily_limit": lim,
                "status": status,
                "update_time": x.get("update_time"),
                "is_opportunity": bool(prem is not None and prem > 3.0 and (vol_wan or 0) > 300),
            })
        rows.sort(key=lambda r: r["premium_pct"] if r["premium_pct"] is not None else -999, reverse=True)
        opp_count = sum(1 for r in rows if r["is_opportunity"])
        return {
            "source": "value300", "degraded": False, "rows": rows,
            "total": len(rows), "opportunity_count": opp_count,
            "note": "来自 value300.cn LOF 溢价套利实时数据（支持一键筛选 溢价率>3% 且 成交额>300万）",
        }

    def _from_radar() -> dict:
        from . import fund_radar
        pr = fund_radar.premium_radar(limit=150)
        lofs = [r for r in (pr.get("rows") or []) if str(r.get("code", "")).startswith(("16", "50"))]
        if not lofs:
            lofs = (pr.get("rows") or [])[:limit]
        out = []
        for r in lofs[:limit]:
            amt = _num(r.get("amount"))
            vol_wan = round(amt / 10000.0, 2) if amt is not None else None
            prem = _num(r.get("premium_pct"))
            out.append({
                **r,
                "volume_wan": vol_wan,
                "status": r.get("status") or "场内监测",
                "is_opportunity": bool(prem is not None and prem > 3.0 and (vol_wan or 0) > 300),
            })
        return {
            "source": f"备灾源({pr.get('source') or 'eastmoney'})", "degraded": True,
            "rows": out, "total": len(out),
            "opportunity_count": sum(1 for r in out if r["is_opportunity"]),
            "note": pr.get("note") or "已切换为场内折溢价备灾源",
        }

    return resilience.run_with_fallback(
        f"v300:lof_arb:v2:{limit}",
        [("value300", _from_v300), ("eastmoney", _from_radar)],
        ttl_seconds=120,
        validate=lambda d: bool(d.get("rows")),
    )


def convertible_bonds(limit: int = 120) -> dict:
    """可转债全量实时监控（东财数据中心全量字段 + 实时报价合并 → value300 → 新浪 hskzz_z 多级备灾）。"""
    def _from_em_full() -> dict:
        # 1) 东财 push2 实时可转债列表（最新价、涨跌幅、成交额）
        j = _get_json(
            "https://push2.eastmoney.com/api/qt/clist/get",
            {"pn": "1", "pz": str(max(limit, 200)), "po": "1", "np": "1", "fltt": "2", "invt": "2",
             "fid": "f6", "fs": "b:MK0354", "fields": "f2,f3,f6,f12,f14"},
            "eastmoney",
        )
        diff = (j.get("data") or {}).get("diff") or []
        rt_map: dict[str, dict] = {str(x.get("f12")): x for x in diff if isinstance(x, dict) and x.get("f12")}

        # 2) 东财 datacenter 可转债基本面与转股条款（转股价、正股、规模、到期日、评级）
        dc_rows = _em_macro("RPT_BOND_CB_LIST", limit=500, sort_col="PUBLIC_START_DATE")
        dc_map = {str(x.get("SECURITY_CODE") or ""): x for x in dc_rows if x.get("SECURITY_CODE")}

        today = datetime.now(BJ).date()
        rows: list[dict] = []
        for code, rt in rt_map.items():
            price = _num(rt.get("f2"))
            if price is None or price <= 0:
                continue
            dc = dc_map.get(code) or {}
            conv_price = _num(dc.get("TRANSFER_PRICE") or dc.get("INITIAL_TRANSFER_PRICE"))
            stock_price = _num(dc.get("CONVERT_STOCK_PRICE"))
            conv_val = _num(dc.get("TRANSFER_VALUE"))
            if conv_val is None and stock_price and conv_price and conv_price > 0:
                conv_val = round(100.0 / conv_price * stock_price, 2)
            prem = _num(dc.get("TRANSFER_PREMIUM_RATIO"))
            if prem is None and conv_val and conv_val > 0:
                prem = round((price - conv_val) / conv_val * 100.0, 2)
            double_low = round(price + prem, 2) if prem is not None else None
            exp_str = str(dc.get("EXPIRE_DATE") or "")[:10]
            rem_years = None
            if len(exp_str) == 10:
                try:
                    rem_years = round(max(0.0, (datetime.strptime(exp_str, "%Y-%m-%d").date() - today).days / 365.25), 2)
                except Exception:
                    pass
            # 简易可转债综合分（低双低 + 合理溢价 + 规模适中）
            score = None
            if double_low is not None:
                score = round(max(20.0, min(98.0, 125.0 - double_low * 0.45)), 1)
            rows.append({
                "code": code,
                "name": str(rt.get("f14") or dc.get("SECURITY_NAME_ABBR") or code),
                "price": price,
                "change_pct": _num(rt.get("f3")),
                "amount": _num(rt.get("f6")),
                "stock_code": str(dc.get("CONVERT_STOCK_CODE") or ""),
                "stock_name": str(dc.get("SECURITY_SHORT_NAME") or ""),
                "stock_price": stock_price,
                "conv_price": conv_price,
                "conversion_value": conv_val,
                "premium_pct": prem,
                "double_low": double_low,
                "issue_size": _num(dc.get("ACTUAL_ISSUE_SCALE")),
                "remaining_years": rem_years,
                "rating": dc.get("RATING"),
                "listing_date": str(dc.get("LISTING_DATE") or "")[:10] or None,
                "conv_start_date": str(dc.get("TRANSFER_START_DATE") or "")[:10] or None,
                "maturity_date": exp_str or None,
                "redeem_trigger_price": _num(dc.get("REDEEM_TRIG_PRICE")),
                "down_revision_trigger_price": _num(dc.get("RESALE_TRIG_PRICE")),
                "score": score,
            })
        if not rows:
            raise RuntimeError("东财可转债为空")
        rows.sort(key=lambda r: (r["double_low"] is None, r["double_low"] if r["double_low"] is not None else 9999.0))
        return {
            "source": "eastmoney(实时+条款融合)",
            "degraded": False,
            "total": len(rows),
            "rows": rows[:limit],
            "note": "实时价格与转股价/转股价值/溢价率/双低值/剩余年限/强赎下修条款实时融合",
        }

    def _from_sina() -> dict:
        r = _http_get(
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
            {"page": "1", "num": str(limit), "sort": "amount", "asc": "0", "node": "hskzz_z"},
            headers={"Referer": "https://finance.sina.com.cn"},
            timeout=8,
        )
        arr = r.json() if r.status_code == 200 else []
        rows = [
            {"code": str(x.get("code") or ""), "name": str(x.get("name") or ""),
             "price": _num(x.get("trade")), "change_pct": _num(x.get("changepercent")),
             "amount": _num(x.get("amount")), "premium_pct": None, "double_low": None}
            for x in (arr if isinstance(arr, list) else []) if isinstance(x, dict) and x.get("code")
        ]
        return {"source": "备灾源(sina)", "degraded": True, "total": len(rows), "rows": rows[:limit],
                "note": "已自动切换新浪可转债备灾数据源"}

    def _from_v300() -> dict:
        v = _v300_get("/api/cb/realtime")
        items = ((v.get("data") or {}).get("items") or []) if isinstance(v.get("data"), dict) else []
        if len(items) < 5:
            raise RuntimeError("value300 可转债列表不完整")
        rows = [
            {
                "code": str(x.get("bond_code") or ""),
                "name": str(x.get("bond_name") or ""),
                "price": _num(x.get("bond_price")),
                "change_pct": _num(x.get("bond_change_pct")),
                "stock_code": str(x.get("stock_code") or ""),
                "stock_name": str(x.get("stock_name") or ""),
                "stock_price": _num(x.get("stock_price")),
                "conv_price": _num(x.get("conv_price")),
                "conversion_value": _num(x.get("conversion_value")),
                "premium_pct": _num(x.get("premium_rate")),
                "double_low": _num(x.get("double_low")),
                "issue_size": _num(x.get("issue_size")),
                "listing_date": x.get("listing_date"),
                "conv_start_date": x.get("conv_start_date"),
                "amount": _num(x.get("bond_amount")),
            }
            for x in items[:limit] if x.get("bond_code")
        ]
        return {"source": "value300", "degraded": False, "total": len(rows), "rows": rows, "note": "来自 value300.cn 可转债实时数据"}

    return resilience.run_with_fallback(
        f"v300:cb:v2:{limit}",
        [("eastmoney", _from_em_full), ("sina", _from_sina), ("value300", _from_v300)],
        ttl_seconds=120,
        validate=lambda d: bool(d.get("rows")),
    )


def etfs_quote_list(category_1: str = "", category_2: str = "", q: str = "", limit: int = 200) -> dict:
    """ETF 全量行情（value300 `/api/etfs/list` → 东财/新浪场内基金备灾）。"""
    def _from_v300() -> dict:
        v = _v300_get("/api/etfs/list?page=1&page_size=100", timeout=10)
        d = v.get("data") or {}
        raw = d.get("data") if isinstance(d, dict) else (d if isinstance(d, list) else [])
        if not raw:
            raise RuntimeError("ETF 列表为空")
        cats1 = sorted({str(x.get("category_1") or "") for x in raw if x.get("category_1")})
        cats2 = sorted({str(x.get("category_2") or "") for x in raw if x.get("category_2")})
        rows = []
        for x in raw:
            code = str(x.get("code") or "")
            mkt = "sh" if code.startswith("5") else "sz"
            rows.append({
                "code": code, "market": mkt, "key": f"{mkt}{code}",
                "name": str(x.get("name") or code),
                "short_name": str(x.get("short_name") or ""),
                "category_1": str(x.get("category_1") or ""),
                "category_2": str(x.get("category_2") or ""),
                "price": _num(x.get("close")),
                "open": _num(x.get("open")),
                "high": _num(x.get("high")),
                "low": _num(x.get("low")),
                "change_pct": _num(x.get("pct_change") if x.get("pct_change") is not None else x.get("pct_chg")),
                "volume": _num(x.get("volume")),
                "amount": _num(x.get("amount")),
                "update_time": x.get("update_time") or x.get("trade_date"),
            })
        return {"source": "value300", "total": len(rows), "categories_1": cats1, "categories_2": cats2, "rows": rows}

    def _from_em() -> dict:
        blk = sources.funds_block(limit=200, sort_field="f6")
        rows = [
            {
                "code": r.get("code"), "market": r.get("market") or "sh",
                "key": f"{r.get('market') or 'sh'}{r.get('code')}",
                "name": r.get("name"), "short_name": r.get("name"),
                "category_1": "场内ETF", "category_2": r.get("kind") or "etf",
                "price": r.get("price"), "open": None, "high": r.get("high"), "low": r.get("low"),
                "change_pct": r.get("change_pct"), "volume": r.get("volume"), "amount": r.get("amount"),
                "update_time": datetime.now(BJ).strftime("%Y-%m-%d %H:%M"),
            }
            for r in (blk.get("rows") or [])
        ]
        return {"source": f"备灾源({blk.get('source') or 'eastmoney'})", "total": len(rows),
                "categories_1": ["场内ETF"], "categories_2": ["etf", "lof"], "rows": rows}

    base = resilience.run_with_fallback(
        "v300:etfs_list:v1",
        [("value300", _from_v300), ("eastmoney", _from_em)],
        ttl_seconds=120,
        validate=lambda d: bool(d.get("rows")),
    )
    rows = base["rows"]
    if category_1:
        rows = [r for r in rows if r.get("category_1") == category_1]
    if category_2:
        rows = [r for r in rows if r.get("category_2") == category_2]
    if q:
        ql = q.strip().lower()
        rows = [r for r in rows if ql in str(r.get("code") or "").lower() or ql in str(r.get("name") or "").lower() or ql in str(r.get("short_name") or "").lower()]
    return {
        "source": base["source"],
        "categories_1": base.get("categories_1") or [],
        "categories_2": base.get("categories_2") or [],
        "total": len(rows),
        "rows": rows[:limit],
    }


def stocks_quote_hub(market: str = "industries", q: str = "", level1: str = "", limit: int = 150) -> dict:
    """股票行情全套：A股行业聚合估值/基本面评分 | A股实时 | 港股 | 美股。"""
    if market == "industries":
        def _v300_ind() -> dict:
            v = _v300_get("/api/stocks/industries")
            rows = ((v.get("data") or {}).get("industries") or []) if isinstance(v.get("data"), dict) else []
            if not rows:
                raise RuntimeError("行业聚合为空")
            l1 = sorted({str(x.get("level1") or "") for x in rows if x.get("level1")})
            return {"source": "value300", "market": "industries", "level1_list": l1, "rows": rows}

        def _em_ind() -> dict:
            blk = sources.sectors_block("industry", 80)
            rows = [
                {
                    "industry_id": r.get("code"), "industry_name": r.get("name"),
                    "level1": "申万/东财行业", "level2": r.get("name"),
                    "total_market_cap": None, "total_profit": None, "total_cash_flow": None,
                    "market_cap_score": None, "profit_score": None,
                    "total_score": round(50.0 + (_num(r.get("change_pct")) or 0) * 5.0, 1),
                    "change_pct": r.get("change_pct"),
                }
                for r in (blk.get("rows") or [])
            ]
            return {"source": f"备灾源({blk.get('source')})", "market": "industries", "level1_list": ["申万/东财行业"], "rows": rows}

        base = resilience.run_with_fallback("v300:stocks:industries", [("value300", _v300_ind), ("eastmoney", _em_ind)], ttl_seconds=300)
        rows = base["rows"]
        if level1:
            rows = [r for r in rows if r.get("level1") == level1]
        if q:
            ql = q.strip().lower()
            rows = [r for r in rows if ql in str(r.get("industry_name") or "").lower() or ql in str(r.get("level2") or "").lower()]
        return {"source": base["source"], "market": "industries", "level1_list": base.get("level1_list") or [], "total": len(rows), "rows": rows[:limit]}

    if market in ("hk", "us"):
        ep = "/api/hk-stocks?page=1&page_size=100" if market == "hk" else "/api/us-stocks?page=1&page_size=100"
        def _v300_overseas() -> dict:
            v = _v300_get(ep)
            d = v.get("data") or {}
            rows = d.get("data") if isinstance(d, dict) else (d if isinstance(d, list) else [])
            if not rows:
                raise RuntimeError(f"{market} 列表为空")
            return {"source": "value300", "market": market, "rows": rows}

        def _em_overseas() -> dict:
            fs = "m:128+t:3,m:128+t:4" if market == "hk" else "m:105,m:106,m:107"
            j = _get_json(
                "https://push2.eastmoney.com/api/qt/clist/get",
                {"pn": "1", "pz": "100", "po": "1", "np": "1", "fltt": "2", "invt": "2",
                 "fid": "f6", "fs": fs, "fields": "f2,f3,f5,f6,f12,f14,f20"},
                "eastmoney",
            )
            diff = (j.get("data") or {}).get("diff") or []
            rows = [
                {"code": str(x.get("f12") or ""), "name": str(x.get("f14") or ""),
                 "price": _num(x.get("f2")), "pct_change": _num(x.get("f3")),
                 "volume": _num(x.get("f5")), "turnover": _num(x.get("f6")),
                 "market_cap_usd": _num(x.get("f20"))}
                for x in diff if isinstance(x, dict) and x.get("f12")
            ]
            return {"source": "备灾源(eastmoney)", "market": market, "rows": rows}

        base = resilience.run_with_fallback(f"v300:stocks:{market}", [("value300", _v300_overseas), ("eastmoney", _em_overseas)], ttl_seconds=180)
        rows = base["rows"]
        if q:
            ql = q.strip().lower()
            rows = [r for r in rows if ql in str(r.get("code") or "").lower() or ql in str(r.get("name") or "").lower()]
        return {"source": base["source"], "market": market, "total": len(rows), "rows": rows[:limit]}

    # A 股实时行情
    all_rows = sources.fetch_all_a_shares()
    rows = all_rows
    if q:
        ql = q.strip().lower()
        rows = [r for r in rows if ql in str(r.get("code") or "").lower() or ql in str(r.get("name") or "").lower() or ql in str(r.get("industry") or "").lower()]
    rows = sorted(rows, key=lambda r: r.get("amount") or 0, reverse=True)
    return {"source": sources.snapshot_info().get("source") or "全市场快照", "market": "a", "total": len(rows), "rows": rows[:limit]}


def otc_funds_list(fund_type: str = "", q: str = "", limit: int = 120) -> dict:
    """场外基金全量排名库（value300 `/api/funds/all` → 本地基金名录备灾）。"""
    def _v300_funds() -> dict:
        v = _v300_get("/api/funds/all?page=1&page_size=100", timeout=18)
        d = v.get("data") or {}
        rows = d.get("data") if isinstance(d, dict) else []
        if not rows:
            raise RuntimeError("场外基金库为空")
        ftypes = sorted({str(x.get("fund_type_category") or x.get("fund_type") or "") for x in rows[:500] if (x.get("fund_type_category") or x.get("fund_type"))})
        return {"source": "value300", "total_universe": d.get("total") or len(rows), "fund_types": ftypes, "rows": rows[:400]}

    def _local_funds() -> dict:
        from . import funds
        hits = funds.search_funds(q or "指数", 80)
        rows = [{"code": h["code"], "name": h["name"], "fund_type_category": h.get("type") or "场外基金",
                 "return_1y": None, "return_3y": None, "return_5y": None, "max_drawdown_5y": None, "sharpe_5y": None} for h in hits]
        return {"source": "备灾源(本地基金名录)", "total_universe": len(rows), "fund_types": ["场外基金"], "rows": rows}

    base = resilience.run_with_fallback("v300:otc_funds:v1", [("value300", _v300_funds), ("local_engine", _local_funds)], ttl_seconds=600)
    rows = base["rows"]
    if fund_type:
        rows = [r for r in rows if (r.get("fund_type_category") == fund_type or r.get("fund_type") == fund_type)]
    if q:
        ql = q.strip().lower()
        rows = [r for r in rows if ql in str(r.get("code") or "").lower() or ql in str(r.get("name") or "").lower()]
    return {
        "source": base["source"],
        "total_universe": base.get("total_universe") or len(rows),
        "fund_types": base.get("fund_types") or [],
        "total": len(rows),
        "rows": rows[:limit],
    }


def market_heatmap(kind: str = "stock", limit: int = 80) -> dict:
    """市场热力图（支持 A股 / ETF / 港股 / 美股 4 市场，带涨跌统计与成交额汇总）。"""
    ep_map = {
        "stock": "/api/a-stocks/heatmap",
        "etf": "/api/etfs/heatmap",
        "hk": "/api/hk-stocks/heatmap",
        "us": "/api/us-stocks/heatmap",
    }
    ep = ep_map.get(kind, "/api/a-stocks/heatmap")

    def _from_v300() -> dict:
        v = _v300_get(ep)
        d = v.get("data")
        rows = d.get("data") if isinstance(d, dict) and isinstance(d.get("data"), list) else (d if isinstance(d, list) else [])
        if not rows:
            raise RuntimeError("热力图为空")
        out = []
        for x in rows[:limit]:
            chg = _num(x.get("pct_change") if x.get("pct_change") is not None else x.get("change_pct"))
            amt = _num(x.get("amount") if x.get("amount") is not None else x.get("market_cap_usd"))
            out.append({
                "code": str(x.get("code") or ""),
                "name": str(x.get("name") or x.get("short_name") or ""),
                "change_pct": chg,
                "amount": amt or 1.0,
                "price": _num(x.get("price")),
                "industry": x.get("industry") or x.get("level2_category") or x.get("category") or x.get("short_name") or "",
            })
        up_c = sum(1 for r in out if (r["change_pct"] or 0) > 0)
        dn_c = sum(1 for r in out if (r["change_pct"] or 0) < 0)
        fl_c = len(out) - up_c - dn_c
        tot_amt = sum(r["amount"] for r in out if r["amount"])
        return {"source": "value300", "kind": kind, "stats": {"total": len(out), "up": up_c, "down": dn_c, "flat": fl_c, "total_amount": tot_amt}, "rows": out}

    def _from_local() -> dict:
        if kind == "etf":
            blk = sources.funds_block(limit=limit, sort_field="f6")
            out = [{"code": r.get("code"), "name": r.get("name"), "change_pct": r.get("change_pct"),
                    "amount": r.get("amount") or 1.0, "price": r.get("price"), "industry": "ETF"} for r in (blk.get("rows") or [])]
        else:
            all_rows = sources.fetch_all_a_shares()
            top = sorted([r for r in all_rows if r.get("amount")], key=lambda x: x["amount"], reverse=True)[:limit]
            out = [{"code": r.get("code"), "name": r.get("name"), "change_pct": r.get("change_pct"),
                    "amount": r.get("amount") or 1.0, "price": r.get("price"), "industry": r.get("industry") or "A股"} for r in top]
        up_c = sum(1 for r in out if (r["change_pct"] or 0) > 0)
        dn_c = sum(1 for r in out if (r["change_pct"] or 0) < 0)
        return {"source": "备灾源(全市场快照)", "kind": kind, "stats": {"total": len(out), "up": up_c, "down": dn_c, "flat": len(out) - up_c - dn_c, "total_amount": sum(r["amount"] for r in out)}, "rows": out}

    return resilience.run_with_fallback(
        f"v300:heatmap:v2:{kind}:{limit}",
        [("value300", _from_v300), ("eastmoney", _from_local)],
        ttl_seconds=120,
        validate=lambda d: bool(d.get("rows")),
    )


# ================================================================
# 2. 13 个数据工具箱（1:1 完整还原 value300.cn/tools/*）
# ================================================================

TOOLBOX_13: list[dict[str, str]] = [
    {"id": "sentiment", "name": "情绪周期", "cat": "量价情绪", "desc": "ETF 价格、成交量、主力资金流与进场/洗盘/拉升/出货周期"},
    {"id": "margin_history", "name": "大盘资金", "cat": "两融杠杆", "desc": "沪深300 与两融余额、融资买入额(MA20)长周期共振"},
    {"id": "industry_breadth", "name": "行业宽度", "cat": "行业广度", "desc": "全市场行业宽度、RSI动量、拥挤度、K线形态与出货风险矩阵"},
    {"id": "margin_trading", "name": "个股资金", "cat": "融资动向", "desc": "个股融资净买入、占流通市值比、3/5/10日变化与资金/性价比评分"},
    {"id": "hot_stocks", "name": "个股热度", "cat": "人气排名", "desc": "人气排名变化、换手率、成交额与估值/基本面/性价比评分"},
    {"id": "social_security", "name": "机构动向", "cat": "重仓明细", "desc": "社保/养老/汇金证金/QFII/险资/券商最新财报重仓与变动明细"},
    {"id": "ai_stock_pick", "name": "行业机会", "cat": "AI量价精选", "desc": "结合行业宽度与量比突破的行业龙头精选与AI量价解读"},
    {"id": "investment_opportunity", "name": "个股机会", "cat": "多池共振", "desc": "机构池/热度池/动量池多因子交叉筛选与综合评分"},
    {"id": "all_weather", "name": "全天候策略", "cat": "资产配置", "desc": "股债商全天候组合净值曲线、基准对比与历史调仓记录"},
    {"id": "hs300_strategy", "name": "大盘趋势", "cat": "指数择时", "desc": "沪深300 大盘趋势策略净值、超额收益与动态仓位曲线"},
    {"id": "ai_etf_prediction", "name": "指数趋势", "cat": "AI多维预测", "desc": "全市场分类 ETF 多策略回测与未来趋势方向预测"},
    {"id": "model_benchmark", "name": "大模型测评", "cat": "AI基准榜", "desc": "主流大模型数学/科学/编程/智能体任务规划评分与定价榜"},
    {"id": "map_markers", "name": "地图标注", "cat": "地缘宏观", "desc": "图层坐标矢量标注画布 + 全球地缘政治冲突事件追踪"},
]

_TOOL_ALIAS = {
    "etf_cycle": "sentiment",
    "margin": "margin_history",
    "stock_flow": "margin_trading",
    "org_flow": "social_security",
    "sector_opp": "ai_stock_pick",
    "stock_opp": "investment_opportunity",
    "hs300_trend": "hs300_strategy",
    "index_trend": "ai_etf_prediction",
    "model_bench": "model_benchmark",
}


def toolbox_data(tool_id: str, symbol: str = "510300", org_type: str = "all") -> dict:
    """13 个数据工具箱 100% 原地完整数据接口（全部多源备灾）。"""
    tid = _TOOL_ALIAS.get(tool_id, tool_id)

    if tid == "industry_breadth":
        d = industry_breadth()
        return {"tool_id": tid, "title": "行业宽度", **d}

    if tid == "sentiment":
        sym = (symbol or "510300").strip()
        def _v300_sent() -> dict:
            h = _v300_get(f"/api/macro/sentiment/history?symbol={sym}", timeout=10)
            hd = h.get("data") or {}
            rows = hd.get("data") or []
            if not rows:
                raise RuntimeError("情绪周期历史为空")
            fmap: dict[str, dict] = {}
            try:
                ff = _v300_get(f"/api/macro/sentiment/fflow?symbol={sym}", timeout=6)
                for x in ((ff.get("data") or {}).get("data") or []):
                    if isinstance(x, dict) and x.get("date"):
                        fmap[str(x["date"])[:10]] = x
            except Exception:
                pass
            merged = []
            for x in rows:
                dt = str(x.get("date") or "")[:10]
                f = fmap.get(dt) or {}
                mn = _num(f.get("main_net_inflow"))
                merged.append({
                    "date": dt,
                    "open": _num(x.get("open")),
                    "close": _num(x.get("close")),
                    "high": _num(x.get("high")),
                    "low": _num(x.get("low")),
                    "volume": _num(x.get("volume")),
                    "rsi_14": _num(x.get("rsi_14")),
                    "rsi_6": _num(x.get("rsi_6")),
                    "macd": _num(x.get("macd")),
                    "macd_hist": _num(x.get("macd_hist")),
                    "adx": _num(x.get("adx")),
                    "entry_indicator": _num(x.get("entry_indicator")),
                    "wash_indicator": _num(x.get("wash_indicator")),
                    "pullup_indicator": _num(x.get("pullup_indicator")),
                    "exit_indicator": _num(x.get("exit_indicator")),
                    "main_net_yi": round(mn / 1e8, 3) if mn is not None else None,
                    "fflow_ma5": round(_num(f.get("ma5")) / 1e8, 3) if _num(f.get("ma5")) is not None else None,
                    "fflow_ma20": round(_num(f.get("ma20")) / 1e8, 3) if _num(f.get("ma20")) is not None else None,
                })
            return {
                "tool_id": tid, "title": "情绪周期", "symbol": sym, "source": "value300",
                "latest": merged[-1] if merged else {},
                "rows": merged,
            }

        def _local_sent() -> dict:
            from . import fund_radar
            d = fund_radar.etf_sentiment_cycle(sym, 260)
            closes = [r["close"] for r in d["series"] if r.get("close") is not None]
            rsis = ind.rsi(closes, 14) if len(closes) >= 20 else [None] * len(d["series"])
            rows = []
            for i, r in enumerate(d["series"]):
                rv = rsis[i] if i < len(rsis) else None
                rows.append({
                    "date": r["date"], "close": r["close"], "volume": r.get("volume"),
                    "rsi_14": round(rv, 2) if rv is not None else None,
                    "entry_indicator": round(max(0.0, (35.0 - rv) / 35.0), 3) if rv is not None else 0.0,
                    "exit_indicator": round(max(0.0, (rv - 70.0) / 30.0), 3) if rv is not None else 0.0,
                    "main_net_yi": r.get("main_net_yi"),
                })
            return {"tool_id": tid, "title": "情绪周期", "symbol": sym, "source": f"备灾源({d['source']})",
                    "latest": rows[-1] if rows else {}, "rows": rows}

        return resilience.run_with_fallback(f"v300:tool:sentiment:{sym}", [("value300", _v300_sent), ("local_engine", _local_sent)], ttl_seconds=300, validate=lambda d: bool(d.get("rows")))

    if tid == "margin_history":
        def _v300_mh() -> dict:
            v = _v300_get("/api/macro/margin-trading/history", timeout=10)
            raw = ((v.get("data") or {}).get("data") or []) if isinstance(v.get("data"), dict) else []
            if not raw:
                raise RuntimeError("两融历史为空")
            # 补充沪深300收盘价（若接口未带）
            hs_map: dict[str, float] = {}
            try:
                krows, _ = sources.fetch_kline_daily("000300", "sh", limit=1000)
                hs_map = {k.date: k.close for k in krows if k.close is not None}
            except Exception:
                pass
            rows = []
            for x in raw:
                dt = str(x.get("date") or "")[:10]
                rows.append({
                    "date": dt,
                    "sh300_close": _num(x.get("sh300_close") or x.get("hs300")) or hs_map.get(dt),
                    "rzmre": _num(x.get("rzmre")),
                    "rzmre_ma20": _num(x.get("rzmre_ma20")),
                    "rzye": _num(x.get("rzye")),
                    "rzye_ma5": _num(x.get("rzye_ma5")),
                    "rzye_ma20": _num(x.get("rzye_ma20")),
                })
            return {"tool_id": tid, "title": "大盘资金（沪深300与两融杠杆）", "source": "value300",
                    "latest": rows[-1] if rows else {}, "rows": rows}

        def _em_mh() -> dict:
            dc = list(reversed(_em_macro("RPTA_RZRQ_LSHJ", 500, sort_col="DIM_DATE")))
            hs_map: dict[str, float] = {}
            try:
                krows, _ = sources.fetch_kline_daily("000300", "sh", limit=500)
                hs_map = {k.date: k.close for k in krows if k.close is not None}
            except Exception:
                pass
            rows = []
            for x in dc:
                dt = str(x.get("DIM_DATE") or "")[:10]
                rzye = _num(x.get("RZYE"))
                rzmre = _num(x.get("RZMRE"))
                rows.append({
                    "date": dt,
                    "sh300_close": hs_map.get(dt),
                    "rzmre": round(rzmre / 1e8, 2) if rzmre is not None else None,
                    "rzye": round(rzye / 1e8, 2) if rzye is not None else None,
                })
            if not rows:
                raise RuntimeError("东财两融历史为空")
            return {"tool_id": tid, "title": "大盘资金（两融杠杆备灾）", "source": "备灾源(eastmoney_dc)",
                    "latest": rows[-1], "rows": rows}

        return resilience.run_with_fallback("v300:tool:margin_history:v2", [("value300", _v300_mh), ("eastmoney_dc", _em_mh)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if tid == "margin_trading":
        def _v300_mt() -> dict:
            v = _v300_get("/api/tools/margin-trading")
            raw = v.get("data") or []
            if not isinstance(raw, list) or not raw:
                raise RuntimeError("个股资金为空")
            rows = []
            for idx, x in enumerate(raw, 1):
                code = str(x.get("code") or "").split(".")[0]
                rows.append({
                    "rank": idx,
                    "code": code,
                    "name": str(x.get("name") or code),
                    "market": x.get("market") or "",
                    "price": _num(x.get("price")),
                    "pct_chg": _num(x.get("pct_chg")),
                    "rzjme": _num(x.get("rzjme") if x.get("rzjme") is not None else ((_num(x.get("rzmre")) or 0) - (_num(x.get("rzche")) or 0))),
                    "rzye": _num(x.get("rzye")),
                    "rzyezb": _num(x.get("rzyezb")),
                    "fin_balance_gr": _num(x.get("fin_balance_gr")),
                    "rchange3d": _num(x.get("rchange3d")),
                    "rchange5d": _num(x.get("rchange5d")),
                    "rchange10d": _num(x.get("rchange10d")),
                    "score": _num(x.get("score")),
                    "total_score": _num(x.get("total_score")),
                })
            return {"tool_id": tid, "title": "个股资金（融资净买入排行）", "source": "value300", "rows": rows}

        def _local_mt() -> dict:
            all_r = sources.fetch_all_a_shares()
            top = sorted([r for r in all_r if r.get("main_inflow") is not None], key=lambda x: x["main_inflow"], reverse=True)[:80]
            rows = [
                {"rank": i + 1, "code": r["code"], "name": r["name"], "price": r.get("price"),
                 "pct_chg": r.get("change_pct"), "rzjme": r.get("main_inflow"), "rzyezb": r.get("turnover"),
                 "fin_balance_gr": None, "rchange3d": None, "rchange5d": None, "rchange10d": None,
                 "score": None, "total_score": None}
                for i, r in enumerate(top)
            ]
            return {"tool_id": tid, "title": "个股资金（主力净流入备灾）", "source": "备灾源(全市场快照)", "rows": rows}

        return resilience.run_with_fallback("v300:tool:margin_trading", [("value300", _v300_mt), ("eastmoney", _local_mt)], ttl_seconds=180, validate=lambda d: bool(d.get("rows")))

    if tid == "hot_stocks":
        def _v300_hot() -> dict:
            v = _v300_get("/api/tools/hot-stocks")
            raw = v.get("data") or []
            if not isinstance(raw, list) or not raw:
                raise RuntimeError("个股热度为空")
            return {"tool_id": tid, "title": "个股热度（全市场人气榜）", "source": "value300", "rows": raw}

        def _local_hot() -> dict:
            all_r = sources.fetch_all_a_shares()
            top = sorted([r for r in all_r if r.get("amount")], key=lambda x: x["amount"], reverse=True)[:80]
            rows = [
                {"rank": i + 1, "his_rank_change": 0, "code": r["code"], "name": r["name"],
                 "industry_name": r.get("industry") or "", "price": r.get("price"), "pct_chg": r.get("change_pct"),
                 "hsl": r.get("turnover"), "turnover": r.get("amount"), "market_cap_score": None, "profit_score": None, "total_score": None}
                for i, r in enumerate(top)
            ]
            return {"tool_id": tid, "title": "个股热度（成交活跃备灾）", "source": "备灾源(全市场快照)", "rows": rows}

        return resilience.run_with_fallback("v300:tool:hot_stocks", [("value300", _v300_hot), ("eastmoney", _local_hot)], ttl_seconds=180, validate=lambda d: bool(d.get("rows")))

    if tid == "social_security":
        ot = org_type or "all"
        def _v300_ss() -> dict:
            types_r = _v300_get("/api/tools/social-security/types")
            types = types_r.get("data") or [{"key": "all", "label": "全部机构"}]
            v = _v300_get(f"/api/tools/social-security?type={ot}&page=1&page_size=80")
            d = v.get("data") or {}
            rows = d.get("rows") or []
            if not rows:
                raise RuntimeError("机构动向为空")
            return {
                "tool_id": tid, "title": "机构动向（财报重仓与变动）", "source": "value300",
                "report_date_name": d.get("report_date_name"), "end_date": d.get("end_date"),
                "org_type": ot, "org_types": types, "total": d.get("total") or len(rows), "rows": rows,
            }

        def _em_ss() -> dict:
            from . import flow
            b = flow.flow_board(40)
            rows = (b.get("org_survey") or {}).get("rows") or []
            return {
                "tool_id": tid, "title": "机构动向（机构调研备灾）", "source": "备灾源(eastmoney_dc)",
                "report_date_name": "近期调研", "org_type": ot,
                "org_types": [{"key": "all", "label": "全部机构"}], "total": len(rows), "rows": rows,
            }

        return resilience.run_with_fallback(f"v300:tool:social_security:{ot}", [("value300", _v300_ss), ("eastmoney_dc", _em_ss)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if tid == "ai_stock_pick":
        def _v300_pick() -> dict:
            v = _v300_get("/api/tools/ai-stock-pick")
            d = v.get("data") or {}
            rows = d.get("stocks") or []
            if not rows:
                raise RuntimeError("行业机会为空")
            return {"tool_id": tid, "title": "行业机会（AI 量价与宽度精选）", "source": "value300",
                    "updated_at": d.get("updated_at"), "total": d.get("total") or len(rows), "rows": rows}

        def _em_pick() -> dict:
            blk = sources.sectors_block("industry", 30)
            rows = [{"code": r.get("code"), "name": r.get("leader") or r.get("name"), "industry_name": r.get("name"),
                     "price": None, "pct_chg": r.get("leader_pct") or r.get("change_pct"), "total_score": None,
                     "comment": "行业强势领涨标的（备灾引擎自动提取）"} for r in (blk.get("rows") or [])]
            return {"tool_id": tid, "title": "行业机会（领涨行业备灾）", "source": f"备灾源({blk.get('source')})", "rows": rows}

        return resilience.run_with_fallback("v300:tool:ai_stock_pick", [("value300", _v300_pick), ("eastmoney", _em_pick)], ttl_seconds=300, validate=lambda d: bool(d.get("rows")))

    if tid == "investment_opportunity":
        def _v300_opp() -> dict:
            v = _v300_get("/api/tools/investment-opportunity")
            d = v.get("data") or {}
            rows = d.get("stocks") or d.get("rows") or d.get("opportunities") or []
            if not rows:
                raise RuntimeError("个股机会为空")
            return {"tool_id": tid, "title": "个股机会（多池共振精选）", "source": "value300",
                    "updated_at": d.get("updated_at"), "source_stats": d.get("source_stats") or {},
                    "excluded_count": d.get("excluded_count"), "total": d.get("total") or len(rows), "rows": rows}

        def _local_opp() -> dict:
            all_r = sources.fetch_all_a_shares()
            picks = [r for r in all_r if r.get("change_pct") is not None and 1.5 <= r["change_pct"] <= 9.5 and (r.get("volume_ratio") or 0) >= 1.3][:40]
            rows = [{"code": r["code"], "name": r["name"], "industry_name": r.get("industry") or "",
                     "price": r.get("price"), "pct_chg": r.get("change_pct"), "total_score": 75.0,
                     "composite_score": 75.0, "signal": "放量突破"} for r in picks]
            return {"tool_id": tid, "title": "个股机会（本地量价共振备灾）", "source": "备灾源(全市场快照)", "source_stats": {}, "rows": rows}

        return resilience.run_with_fallback("v300:tool:investment_opp", [("value300", _v300_opp), ("eastmoney", _local_opp)], ttl_seconds=300, validate=lambda d: bool(d.get("rows")))

    if tid in ("all_weather", "hs300_strategy"):
        ep = "/api/macro/all-weather/strategy" if tid == "all_weather" else "/api/macro/hs300-strategy/strategy"
        title = "全天候资产配置策略" if tid == "all_weather" else "沪深300 大盘趋势策略"

        def _v300_strat() -> dict:
            v = _v300_get(ep, timeout=10)
            d = v.get("data") or {}
            summ = dict(d.get("summary") or {})
            if summ.get("win_rate") and float(summ["win_rate"]) > 100.0:
                summ["win_rate"] = round(float(summ["win_rate"]) / 100.0, 2)
            rc = d.get("return_curve") or []
            bc = d.get("benchmark_curve") or []
            bmap = {}
            for x in bc:
                if isinstance(x, dict) and x.get("date"):
                    bmap[str(x["date"])[:10]] = _num(x.get("value") if x.get("value") is not None else x.get("close"))
            b0 = None
            pts = []
            for x in rc:
                if not isinstance(x, dict):
                    continue
                dt = str(x.get("date") or "")[:10]
                pv = _num(x.get("portfolio_value") if x.get("portfolio_value") is not None else x.get("portfolio_return"))
                bv = bmap.get(dt)
                if b0 is None and bv:
                    b0 = bv
                b_norm = round(bv / b0, 4) if (bv and b0) else None
                pts.append({
                    "date": dt,
                    "strategy": pv,
                    "return_pct": _num(x.get("portfolio_return")),
                    "benchmark": b_norm,
                    "position_ratio": _num(x.get("position_ratio")),
                })
            return {
                "tool_id": tid, "title": title, "source": "value300",
                "summary": summ, "points": pts,
                "rebalance_records": (d.get("rebalance_records") or [])[-30:],
                "trade_records": (d.get("trade_records") or [])[-50:],
            }

        def _local_strat() -> dict:
            krows, src = sources.fetch_kline_daily("000300", "sh", limit=500)
            c0 = krows[0].close if krows and krows[0].close else 1.0
            pts = [{"date": k.date, "strategy": round(k.close / c0, 4), "benchmark": round(k.close / c0, 4)} for k in krows if k.close]
            return {"tool_id": tid, "title": f"{title}（基准备灾）", "source": f"备灾源({src})",
                    "summary": {}, "points": pts, "rebalance_records": [], "trade_records": []}

        return resilience.run_with_fallback(f"v300:tool:{tid}:v2", [("value300", _v300_strat), ("local_engine", _local_strat)], ttl_seconds=600, validate=lambda d: bool(d.get("points")))

    if tid == "ai_etf_prediction":
        sym = (symbol or "510300").strip()
        def _build_etf_pred() -> dict:
            etf_list: list[dict] = []
            src = "value300+本地多因子引擎"
            try:
                v = _v300_get("/api/tools/ai-etf-prediction/etf-list", timeout=8)
                etf_list = v.get("data") or []
            except Exception:
                src = "本地多因子引擎"
                etf_list = [
                    {"code": "510300", "name": "沪深300ETF", "short_name": "沪深300", "category_1": "国内指数", "category_2": "宽基"},
                    {"code": "510500", "name": "中证500ETF", "short_name": "中证500", "category_1": "国内指数", "category_2": "宽基"},
                    {"code": "588000", "name": "科创50ETF", "short_name": "科创50", "category_1": "国内指数", "category_2": "宽基"},
                    {"code": "159915", "name": "创业板ETF", "short_name": "创业板", "category_1": "国内指数", "category_2": "宽基"},
                    {"code": "159941", "name": "纳指ETF", "short_name": "纳指100", "category_1": "海外指数", "category_2": "美股"},
                    {"code": "518880", "name": "黄金ETF", "short_name": "黄金", "category_1": "商品", "category_2": "贵金属"},
                ]
            mkt = "sh" if sym.startswith("5") else "sz"
            krows, ksrc = sources.fetch_kline_daily(sym, mkt, limit=600)
            closes = [k.close for k in krows if k.close is not None]
            ma5 = ind.sma(closes, 5)
            ma20 = ind.sma(closes, 20)
            ma60 = ind.sma(closes, 60)
            rsi14 = ind.rsi(closes, 14)
            # 确定性双均线+RSI动量择时净值回测
            nav, peak, max_dd, pos = 1.0, 1.0, 0.0, 0
            c0 = closes[0] if closes else 1.0
            curve = []
            for i, k in enumerate(krows):
                if k.close is None:
                    continue
                if i > 0 and closes[i - 1] > 0:
                    ret = (closes[i] / closes[i - 1]) - 1.0
                    if pos == 1:
                        nav *= (1.0 + ret)
                if ma5[i] is not None and ma20[i] is not None:
                    pos = 1 if (ma5[i] > ma20[i] and (rsi14[i] or 50) < 82) else 0
                peak = max(peak, nav)
                max_dd = min(max_dd, (nav / peak - 1.0) * 100.0)
                curve.append({
                    "date": k.date,
                    "close": round(k.close, 4),
                    "strategy": round(nav, 4),
                    "benchmark": round(k.close / c0, 4),
                    "signal": pos,
                })
            strat_ret = round((nav - 1.0) * 100.0, 2)
            bench_ret = round(((closes[-1] / c0) - 1.0) * 100.0, 2) if closes else 0.0
            last_rsi = rsi14[-1] if rsi14 else None
            direction = "看多" if pos == 1 else "观望/防守"
            return {
                "tool_id": tid, "title": "指数趋势（AI 多因子择时预测）", "symbol": sym, "source": f"{src}({ksrc})",
                "etf_list": etf_list[:150],
                "summary": {
                    "strategy_return": strat_ret,
                    "benchmark_return": bench_ret,
                    "excess_return": round(strat_ret - bench_ret, 2),
                    "max_drawdown": round(max_dd, 2),
                    "direction": direction,
                    "rsi_14": round(last_rsi, 1) if last_rsi is not None else None,
                    "latest_date": curve[-1]["date"] if curve else None,
                    "latest_close": curve[-1]["close"] if curve else None,
                },
                "points": curve,
            }

        return resilience.run_with_fallback(f"v300:tool:etf_pred:{sym}", [("value300", _build_etf_pred)], ttl_seconds=300, validate=lambda d: bool(d.get("points")))

    if tid == "model_benchmark":
        def _v300_mb() -> dict:
            v = _v300_get("/api/tools/model-benchmark")
            d = v.get("data") or {}
            bench = d.get("benchmark") or []
            if not bench:
                raise RuntimeError("大模型测评为空")
            from . import strategies
            strat_rows = [{"key": k, "name": sv["name"], "desc": sv["desc"]} for k, sv in strategies.STRATEGIES.items()]
            return {
                "tool_id": tid, "title": "大模型测评（AI 推理与编程综合榜）", "source": "value300",
                "benchmark": bench, "providers": d.get("providers") or d.get("free_models") or [],
                "strategies": strat_rows,
            }

        def _local_mb() -> dict:
            from . import strategies
            strat_rows = [{"key": k, "name": sv["name"], "desc": sv["desc"]} for k, sv in strategies.STRATEGIES.items()]
            return {"tool_id": tid, "title": "量化模型与策略基准", "source": "备灾源(本地策略引擎)", "benchmark": [], "providers": [], "strategies": strat_rows}

        return resilience.run_with_fallback("v300:tool:model_benchmark", [("value300", _v300_mb), ("local_engine", _local_mb)], ttl_seconds=1800)

    if tid == "map_markers":
        def _v300_map() -> dict:
            mk = _v300_get("/api/tools/map-markers")
            ly = _v300_get("/api/tools/map-markers/layers")
            cf = _v300_get("/api/tools/geopolitical-conflicts")
            markers = mk.get("data") or []
            layers = ly.get("data") or []
            conflicts = ((cf.get("data") or {}).get("elements") or []) if isinstance(cf.get("data"), dict) else []
            return {
                "tool_id": tid, "title": "地图标注与全球地缘宏观追踪", "source": "value300",
                "layers": layers, "markers": markers, "conflicts": conflicts[:30],
            }

        def _local_map() -> dict:
            return {"tool_id": tid, "title": "地图标注与全球地缘宏观追踪", "source": "备灾源(本地)", "layers": [], "markers": [], "conflicts": []}

        return resilience.run_with_fallback("v300:tool:map_markers", [("value300", _v300_map), ("local_engine", _local_map)], ttl_seconds=600)

    # 兼容旧 heatmap
    h = market_heatmap("stock", 60)
    return {"tool_id": tid, "title": "市场热力图", **h}


# ================================================================
# 3. 8 类宏观经济数据（1:1 完整还原 value300.cn/macro/*）
# ================================================================

MACRO_8_ITEMS: list[dict[str, str]] = [
    {"id": "a_stock", "name": "A股走势", "desc": "沪深300、方向信号、PE/PB/ROE、股债利差、中美国债与预测线"},
    {"id": "us_stock", "name": "美股走势", "desc": "纳指100ETF与核心通胀、名义/实际利率、失业率、美债10Y/2-10利差"},
    {"id": "gold", "name": "黄金走势", "desc": "黄金ETF、央行黄金储备、实际利率、核心通胀与价格预测"},
    {"id": "cycle", "name": "经济周期", "desc": "沪深300 与 M1/M2 增速、M1-M2剪刀差、社融增量"},
    {"id": "operation", "name": "经济运行", "desc": "沪深300 与 CPI/PPI 当月及同比、PMI 荣枯线(50)"},
    {"id": "troika", "name": "三驾马车", "desc": "消费/出口/投资当月额与当月同比、累计同比（双层表头全量历史）"},
    {"id": "ai_macro", "name": "AI宏观", "desc": "经济周期定性、大类资产配置建议、三大市场研判与风险提示"},
    {"id": "ai_house", "name": "AI房价", "desc": "70城AI房价研判、GDP÷二手均价性价比TOP5/后5 + 70城指数全表"},
]


def macro_overview() -> dict:
    return {"as_of": datetime.now(BJ).isoformat(timespec="seconds"), "items": MACRO_8_ITEMS}


def macro_detail(item: str = "a_stock", years: int = 10, metric: str = "pe") -> dict:
    """8 类宏观经济数据全量无损接口（客户端即时切 近1/3/5/10年、指标与多选对比框）。"""
    title = next((x["name"] for x in MACRO_8_ITEMS if x["id"] == item), item)

    if item == "a_stock":
        def _v300_a() -> dict:
            h = _v300_get("/api/macro/market-valuation/history", timeout=10)
            h_rows = ((h.get("data") or {}).get("data") or [])
            if not h_rows:
                raise RuntimeError("A股估值历史为空")
            sig = {}
            try:
                sig = ((_v300_get("/api/macro/market-valuation/forecast-signal", timeout=8).get("data") or {}).get("data") or {})
            except Exception:
                pass
            spread_map: dict[str, dict] = {}
            try:
                sp = _v300_get("/api/macro/equity-bond-spread/history", timeout=10)
                for x in ((sp.get("data") or {}).get("data") or []):
                    dt = str(x.get("date") or "")[:10]
                    if dt:
                        spread_map[dt] = x
            except Exception:
                pass
            rows = []
            for x in h_rows:
                dt = str(x.get("date") or "")[:10]
                sp_row = spread_map.get(dt) or {}
                pe = _num(x.get("pe_ratio"))
                cn10 = _num(sp_row.get("cn10"))
                us10 = _num(sp_row.get("us10"))
                ebs = _num(sp_row.get("equity_bond_spread"))
                if ebs is None and pe and pe > 0 and cn10 is not None:
                    ebs = round(100.0 / pe - cn10, 4)
                cn_us = round(cn10 - us10, 4) if (cn10 is not None and us10 is not None) else None
                rows.append({
                    "date": dt,
                    "close": _num(x.get("close")),
                    "pe_ratio": pe,
                    "pb_ratio": _num(x.get("pb_ratio")),
                    "roe_ratio": _num(x.get("roe_ratio")),
                    "equity_bond_spread": ebs,
                    "cn10": cn10,
                    "us10": us10,
                    "cn_us_spread": cn_us,
                })
            # 预测虚线序列（合并 historical + forecast）
            fc_line = []
            for x in (sig.get("historical") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("date") or x.get("month") or "")[:10], "price": _num(x.get("price")), "is_forecast": False})
            for x in (sig.get("forecast") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("date") or x.get("month") or "")[:10], "price": _num(x.get("price")), "is_forecast": True})
            last = rows[-1] if rows else {}
            sig_cn = {"bullish": "看涨", "bearish": "看跌", "neutral": "中性"}.get(str(sig.get("signal") or "").lower(), str(sig.get("signal") or "中性"))
            return {
                "item": item, "title": title, "source": "value300",
                "signal_bar": {
                    "signal": sig_cn,
                    "raw_signal": sig.get("signal") or "neutral",
                    "pe_percentile": _num(sig.get("pe_percentile")),
                    "spread_percentile": _num(sig.get("spread_percentile")),
                    "score": _num(sig.get("score")),
                    "latest_date": last.get("date") or sig.get("date"),
                    "hs300": last.get("close") or _num(sig.get("hs300")),
                    "pe_ratio": last.get("pe_ratio") or _num(sig.get("pe_ratio")),
                    "pb_ratio": last.get("pb_ratio"),
                    "equity_bond_spread": last.get("equity_bond_spread") or _num(sig.get("equity_bond_spread")),
                },
                "forecast_line": fc_line,
                "rows": rows,
                "points": [{"date": r["date"], "close": r["close"]} for r in rows[-750:] if r["close"] is not None],
            }

        def _fallback_a() -> dict:
            krows, src = sources.fetch_kline_daily("000300", "sh", limit=750)
            rows = [{"date": k.date, "close": k.close, "pe_ratio": None, "pb_ratio": None, "roe_ratio": None,
                     "equity_bond_spread": None, "cn10": None, "us10": None, "cn_us_spread": None} for k in krows if k.close is not None]
            return {
                "item": item, "title": title, "source": f"备灾源({src})",
                "signal_bar": {"signal": "中性", "latest_date": rows[-1]["date"] if rows else None, "hs300": rows[-1]["close"] if rows else None},
                "forecast_line": [], "rows": rows, "points": [{"date": r["date"], "close": r["close"]} for r in rows],
            }

        return resilience.run_with_fallback("v300:macro:a_stock:v2", [("value300", _v300_a), ("eastmoney", _fallback_a)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "us_stock":
        def _v300_us() -> dict:
            v = _v300_get("/api/macro/us-stock-cycle/data", timeout=10)
            raw = ((v.get("data") or {}).get("data") or [])
            if not raw:
                raise RuntimeError("美股周期为空")
            fc = {}
            try:
                fc = ((_v300_get("/api/macro/us-stock-cycle/price-forecast", timeout=8).get("data") or {}).get("data") or {})
            except Exception:
                pass
            # 按月聚合月度历史表（与 value300 历史数据表一致），同时保留日线
            monthly: dict[str, dict] = {}
            daily = []
            for x in raw:
                dt = str(x.get("date") or "")[:10]
                if not dt:
                    continue
                price = _num(x.get("price"))
                infl = _num(x.get("inflation_rate"))
                nom = _num(x.get("interest_rate") if x.get("interest_rate") is not None else x.get("nominal_rate"))
                real = _num(x.get("real_rate"))
                if real is None and nom is not None and infl is not None:
                    real = round(nom - infl, 2)
                row = {
                    "date": dt, "month": dt[:7], "us_stock_price": price,
                    "gold_reserve": _num(x.get("gold_reserve")),
                    "inflation_rate": infl, "nominal_rate": nom, "real_rate": real,
                    "unemployment_rate": _num(x.get("unemployment_rate")),
                    "us10": _num(x.get("us10")), "us2_10": _num(x.get("spread") if x.get("spread") is not None else x.get("us2_10")),
                }
                daily.append(row)
                monthly[dt[:7]] = row
            m_rows = [monthly[k] for k in sorted(monthly.keys())]
            fc_line = []
            for x in (fc.get("historical") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("month") or x.get("date") or ""), "price": _num(x.get("price")), "is_forecast": False})
            for x in (fc.get("forecast") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("month") or x.get("date") or ""), "price": _num(x.get("price")), "is_forecast": True})
            return {
                "item": item, "title": title, "source": "value300",
                "latest": m_rows[-1] if m_rows else {},
                "rows": m_rows, "daily_rows": daily[-2200:], "forecast_line": fc_line,
                "points": [{"date": r["month"], "close": r["us_stock_price"]} for r in m_rows if r["us_stock_price"] is not None],
            }

        def _fallback_us() -> dict:
            krows, src = sources.fetch_kline_daily("159941", "sz", limit=750)
            rows = [{"date": k.date, "month": k.date[:7], "us_stock_price": k.close} for k in krows if k.close is not None]
            return {"item": item, "title": title, "source": f"备灾源({src})", "latest": rows[-1] if rows else {}, "rows": rows, "daily_rows": rows, "forecast_line": [], "points": [{"date": r["date"], "close": r["us_stock_price"]} for r in rows]}

        return resilience.run_with_fallback("v300:macro:us_stock:v2", [("value300", _v300_us), ("eastmoney", _fallback_us)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "gold":
        def _v300_gold() -> dict:
            v = _v300_get("/api/macro/gold-analysis/monthly-summary", timeout=10)
            raw = ((v.get("data") or {}).get("data") or [])
            if not raw:
                raise RuntimeError("黄金数据为空")
            rows = sorted(raw, key=lambda x: str(x.get("month") or ""))
            fc = {}
            try:
                fc = ((_v300_get("/api/macro/gold-analysis/price-forecast", timeout=8).get("data") or {}).get("data") or {})
            except Exception:
                pass
            fc_line = []
            for x in (fc.get("historical") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("month") or ""), "price": _num(x.get("price")), "is_forecast": False})
            for x in (fc.get("forecast") or []):
                if isinstance(x, dict) and _num(x.get("price")) is not None:
                    fc_line.append({"date": str(x.get("month") or ""), "price": _num(x.get("price")), "is_forecast": True})
            return {
                "item": item, "title": title, "source": "value300",
                "latest": rows[-1] if rows else {}, "rows": rows, "forecast_line": fc_line,
                "points": [{"date": str(r.get("month") or ""), "close": _num(r.get("gold_price"))} for r in rows if _num(r.get("gold_price")) is not None],
            }

        def _fallback_gold() -> dict:
            krows, src = sources.fetch_kline_daily("518880", "sh", limit=750)
            rows = [{"month": k.date, "gold_price": k.close} for k in krows if k.close is not None]
            return {"item": item, "title": title, "source": f"备灾源({src})", "latest": rows[-1] if rows else {}, "rows": rows, "forecast_line": [], "points": [{"date": r["month"], "close": r["gold_price"]} for r in rows]}

        return resilience.run_with_fallback("v300:macro:gold:v2", [("value300", _v300_gold), ("eastmoney", _fallback_gold)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "cycle":
        def _v300_cycle() -> dict:
            v = _v300_get("/api/macro/economic-cycle/data", timeout=10)
            raw = ((v.get("data") or {}).get("data") or [])
            if not raw:
                raise RuntimeError("经济周期为空")
            rows = sorted(raw, key=lambda x: str(x.get("date") or ""))
            return {
                "item": item, "title": title, "source": "value300",
                "latest": rows[-1] if rows else {}, "rows": rows,
                "points": [{"date": str(r.get("date") or ""), "close": _num(r.get("m1_m2_diff"))} for r in rows if _num(r.get("m1_m2_diff")) is not None],
            }

        def _em_cycle() -> dict:
            dc = list(reversed(_em_macro("RPT_ECONOMY_CURRENCY_SUPPLY", 120)))
            rows = []
            for r in dc:
                m1 = _num(r.get("CURRENCY_SAME"))
                m2 = _num(r.get("BASIC_CURRENCY_SAME"))
                rows.append({
                    "date": str(r.get("REPORT_DATE") or "")[:7],
                    "sh300_index": None, "m1_growth": m1, "m2_growth": m2,
                    "m1_m2_diff": round(m1 - m2, 2) if (m1 is not None and m2 is not None) else None,
                    "social_financing": None,
                })
            if not rows:
                raise RuntimeError("东财货币供应为空")
            return {"item": item, "title": title, "source": "备灾源(eastmoney_dc)", "latest": rows[-1], "rows": rows, "points": [{"date": r["date"], "close": r["m1_growth"]} for r in rows if r["m1_growth"] is not None]}

        return resilience.run_with_fallback("v300:macro:cycle:v2", [("value300", _v300_cycle), ("eastmoney_dc", _em_cycle)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "operation":
        def _v300_op() -> dict:
            v = _v300_get("/api/macro/economic-operation/monthly-summary", timeout=10)
            raw = ((v.get("data") or {}).get("data") or [])
            if not raw:
                raise RuntimeError("经济运行为空")
            hs_map: dict[str, float] = {}
            try:
                vh = _v300_get("/api/macro/economic-operation/hs300", timeout=6)
                for x in ((vh.get("data") or {}).get("data") or []):
                    ym = _ym(str(x.get("date") or x.get("month") or ""))
                    val = _num(x.get("close") or x.get("hs300"))
                    if ym and val is not None:
                        hs_map[ym] = val
            except Exception:
                pass
            if not hs_map:
                try:
                    krows, _ = sources.fetch_kline_daily("000300", "sh", limit=1000)
                    for k in krows:
                        if k.close is not None:
                            hs_map[k.date[:7]] = k.close
                except Exception:
                    pass
            rows = []
            for x in raw:
                ym = _ym(str(x.get("date") or x.get("month") or ""))
                rows.append({
                    "month": ym,
                    "month_label": _fmt_month_cn(ym),
                    "hs300": _num(x.get("hs300")) or hs_map.get(ym),
                    "cpi_current": _num(x.get("cpi_current")),
                    "cpi_yoy": _num(x.get("cpi_yoy")),
                    "ppi_current": _num(x.get("ppi_current")),
                    "ppi_yoy": _num(x.get("ppi_yoy")),
                    "pmi": _num(x.get("pmi")),
                })
            rows.sort(key=lambda r: r["month"])
            return {
                "item": item, "title": title, "source": "value300",
                "latest": rows[-1] if rows else {}, "rows": rows,
                "points": [{"date": r["month"], "close": r["cpi_yoy"]} for r in rows if r["cpi_yoy"] is not None],
            }

        def _em_op() -> dict:
            cpi = list(reversed(_em_macro("RPT_ECONOMY_CPI", 120)))
            rows = [{"month": str(r.get("REPORT_DATE") or "")[:7], "month_label": _fmt_month_cn(str(r.get("REPORT_DATE") or "")),
                     "hs300": None, "cpi_current": _num(r.get("NATIONAL_BASE")), "cpi_yoy": _num(r.get("NATIONAL_SAME")),
                     "ppi_current": None, "ppi_yoy": None, "pmi": None} for r in cpi]
            if not rows:
                raise RuntimeError("东财CPI为空")
            return {"item": item, "title": title, "source": "备灾源(eastmoney_dc)", "latest": rows[-1], "rows": rows, "points": [{"date": r["month"], "close": r["cpi_yoy"]} for r in rows if r["cpi_yoy"] is not None]}

        return resilience.run_with_fallback("v300:macro:operation:v2", [("value300", _v300_op), ("eastmoney_dc", _em_op)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "troika":
        def _v300_troika() -> dict:
            v = _v300_get("/api/macro/three-engines/data", timeout=10)
            raw = ((v.get("data") or {}).get("data") or [])
            if not raw:
                raise RuntimeError("三驾马车为空")
            rows = []
            for x in raw:
                ym = _ym(str(x.get("month") or ""))
                rows.append({
                    "month": ym,
                    "month_label": _fmt_month_cn(ym),
                    "consumption_current": _num(x.get("consumption_current")),
                    "consumption_yoy": _num(x.get("consumption_yoy")),
                    "consumption_cumulative_yoy": _num(x.get("consumption_cumulative_yoy")),
                    "export_current_amount": _num(x.get("export_current_amount")),
                    "export_current_yoy": _num(x.get("export_current_yoy") if x.get("export_current_yoy") is not None else x.get("export_yoy")),
                    "export_cumulative_yoy": _num(x.get("export_cumulative_yoy")),
                    "investment_current": _num(x.get("investment_current")),
                    "investment_yoy": _num(x.get("investment_yoy")),
                    "investment_cumulative_yoy": _num(x.get("investment_cumulative_yoy")),
                })
            rows.sort(key=lambda r: r["month"])
            return {
                "item": item, "title": title, "source": "value300",
                "latest": rows[-1] if rows else {},
                "rows": rows,
                "points": [{"date": r["month"], "close": r["investment_yoy"]} for r in rows if r["investment_yoy"] is not None],
            }

        def _em_troika() -> dict:
            dc = list(reversed(_em_macro("RPT_ECONOMY_TOTAL_RETAIL", 120)))
            rows = [{
                "month": str(r.get("REPORT_DATE") or "")[:7],
                "month_label": _fmt_month_cn(str(r.get("REPORT_DATE") or "")),
                "consumption_current": _num(r.get("RETAIL_TOTAL")),
                "consumption_yoy": _num(r.get("RETAIL_TOTAL_SAME")),
                "consumption_cumulative_yoy": _num(r.get("RETAIL_TOTAL_ACCUMULATE")),
                "export_current_amount": None, "export_current_yoy": None, "export_cumulative_yoy": None,
                "investment_current": None, "investment_yoy": None, "investment_cumulative_yoy": None,
            } for r in dc]
            if not rows:
                raise RuntimeError("东财社零为空")
            return {"item": item, "title": title, "source": "备灾源(eastmoney_dc)", "latest": rows[-1], "rows": rows, "points": [{"date": r["month"], "close": r["consumption_yoy"]} for r in rows if r["consumption_yoy"] is not None]}

        return resilience.run_with_fallback("v300:macro:troika:v2", [("value300", _v300_troika), ("eastmoney_dc", _em_troika)], ttl_seconds=600, validate=lambda d: bool(d.get("rows")))

    if item == "ai_macro":
        def _v300_ai_macro() -> dict:
            v = _v300_get("/api/tools/ai-macro", timeout=10)
            d = v.get("data") or {}
            if not d.get("summary"):
                raise RuntimeError("AI宏观为空")
            return {"item": item, "title": title, "source": "value300", "report": d, "points": []}

        def _local_ai_macro() -> dict:
            return {
                "item": item, "title": title, "source": "备灾源(本地宏观合成)",
                "report": {
                    "summary": "当前市场处于宏观数据震荡切换期，建议保持股债金均衡配置，关注低估宽基与高股息防守。",
                    "cycle_phase": "震荡筑底",
                    "asset_allocation": "A股 35%（宽基+红利） / 债券 35% / 黄金 20% / 现金 10%",
                    "a_stock_analysis": "沪深300 估值处于历史中枢区间，等待社融与内需数据进一步确认。",
                    "us_analysis": "美股科技权重高估值消化中，关注美债10Y与实际利率变化。",
                    "gold_analysis": "央行购金与地缘风险提供长期底部支撑，适合作为组合底仓。",
                    "signals": [], "risks": ["外需波动与地缘摩擦风险", "国内有效需求恢复节奏不及预期"],
                    "timestamp": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
                },
                "points": [],
            }

        return resilience.run_with_fallback("v300:macro:ai_macro:v2", [("value300", _v300_ai_macro), ("local_engine", _local_ai_macro)], ttl_seconds=600, validate=lambda d: bool(d.get("report")))

    # ai_house（合并 AI房价研判 + 70城房价指数全表 + GDP/二手均价性价比排行）
    def _v300_house() -> dict:
        ai_rep = {}
        try:
            ai_rep = (_v300_get("/api/tools/ai-house", timeout=8).get("data") or {})
        except Exception:
            pass
        hp = _v300_get("/api/macro/house-price/latest", timeout=10)
        d = hp.get("data") or {}
        rows = d.get("data") or []
        if not rows and not ai_rep:
            raise RuntimeError("房价数据为空")
        new_up = sum(1 for r in rows if (_num(r.get("new_house_mom")) or 100) > 100)
        new_dn = sum(1 for r in rows if (_num(r.get("new_house_mom")) or 100) < 100)
        sec_up = sum(1 for r in rows if (_num(r.get("second_hand_mom")) or 100) > 100)
        sec_dn = sum(1 for r in rows if (_num(r.get("second_hand_mom")) or 100) < 100)
        # 计算房价性价比 = 城市GDP(亿) ÷ 二手房均价(元/㎡)
        cp_list = []
        for r in rows:
            gdp = _num(r.get("gdp"))
            sp = _num(r.get("second_price"))
            if gdp and sp and sp > 0:
                cp_list.append({"city": r.get("city"), "gdp": gdp, "second_price": sp, "ratio": round(gdp / sp, 3)})
        cp_list.sort(key=lambda x: x["ratio"], reverse=True)
        return {
            "item": item, "title": title, "source": "value300",
            "latest_date": d.get("latest_date") or ai_rep.get("latest_date"),
            "report": ai_rep,
            "stats": {"total_cities": len(rows), "new_up": new_up, "new_down": new_dn, "second_up": sec_up, "second_down": sec_dn},
            "cost_perf": {"top5": cp_list[:5], "bottom5": list(reversed(cp_list[-5:])) if len(cp_list) >= 5 else []},
            "table": rows, "points": [],
        }

    def _fallback_house() -> dict:
        krows, src = sources.fetch_kline_daily("512200", "sh", limit=250)
        return {
            "item": item, "title": title, "source": f"备灾源({src})",
            "latest_date": krows[-1].date if krows else None,
            "report": {"title": "房地产板块代理走势（备灾）", "summary": "实时70城数据暂不可达，已展示房地产ETF(512200)走势作为代理参考。"},
            "stats": {"total_cities": 0, "new_up": 0, "new_down": 0, "second_up": 0, "second_down": 0},
            "cost_perf": {"top5": [], "bottom5": []},
            "table": [], "points": [{"date": k.date, "close": k.close} for k in krows if k.close is not None],
        }

    return resilience.run_with_fallback("v300:macro:ai_house:v2", [("value300", _v300_house), ("eastmoney", _fallback_house)], ttl_seconds=600, validate=lambda d: bool(d.get("table") or d.get("report")))


# ================================================================
# 4. 5 大经济周期产业链（含节点连线思维导图 + 龙头实时行情）
# ================================================================

CYCLE_LABELS = {
    "recovery": "复苏期",
    "overheat": "扩张期",
    "stagflation": "滞胀期",
    "recession": "衰退期",
    "uncategorized": "未分类",
}

SECTOR_LABELS = {
    "tech": "科技", "finance": "金融", "consumer": "消费", "healthcare": "医疗",
    "industrial": "工业", "materials": "材料", "energy": "能源", "utilities": "公用事业",
}


def industry_chains() -> dict:
    """5 大经济周期产业链（value300 `/api/industry-chain/grouped` → 本地结构化图谱备灾）。"""
    def _from_v300() -> dict:
        v = _v300_get("/api/industry-chain/grouped")
        grouped = v.get("data") or {}
        if not isinstance(grouped, dict) or not grouped:
            raise RuntimeError("产业链分组为空")
        groups = []
        for phase in ("recovery", "overheat", "stagflation", "recession", "uncategorized"):
            sub = grouped.get(phase) or {}
            sectors = []
            items = []
            if isinstance(sub, dict):
                for ind_key, arr in sub.items():
                    if isinstance(arr, list) and arr:
                        sec_label = SECTOR_LABELS.get(ind_key, ind_key)
                        sec_items = [{**c, "industry_group": ind_key, "industry_label": sec_label} for c in arr]
                        sectors.append({"key": ind_key, "label": sec_label, "chains": sec_items})
                        items.extend(sec_items)
            groups.append({"phase": phase, "label": CYCLE_LABELS[phase], "sectors": sectors, "chains": items})
        return {"source": "value300", "groups": groups, "note": "来自 value300.cn 五大经济周期 × 八大行业产业链图谱"}

    def _from_local() -> dict:
        groups = [
            {"phase": "recovery", "label": "复苏期", "sectors": [{"key": "tech", "label": "科技", "chains": [
                {"id": 101, "name": "AI 算力与半导体", "industry_group": "tech", "industry_label": "科技", "description": "芯片设备/晶圆/光模块"},
            ]}], "chains": [{"id": 101, "name": "AI 算力与半导体", "industry_group": "tech", "industry_label": "科技", "description": "芯片设备/晶圆/光模块"}]},
            {"phase": "overheat", "label": "扩张期", "sectors": [{"key": "materials", "label": "材料", "chains": [
                {"id": 201, "name": "有色金属与新能源", "industry_group": "materials", "industry_label": "材料", "description": "锂矿/铜金/动力电池"},
            ]}], "chains": [{"id": 201, "name": "有色金属与新能源", "industry_group": "materials", "industry_label": "材料", "description": "锂矿/铜金/动力电池"}]},
            {"phase": "stagflation", "label": "滞胀期", "sectors": [{"key": "energy", "label": "能源", "chains": [
                {"id": 301, "name": "高股息能源红利", "industry_group": "energy", "industry_label": "能源", "description": "煤炭/油气/水电"},
            ]}], "chains": [{"id": 301, "name": "高股息能源红利", "industry_group": "energy", "industry_label": "能源", "description": "煤炭/油气/水电"}]},
            {"phase": "recession", "label": "衰退期", "sectors": [{"key": "healthcare", "label": "医疗", "chains": [
                {"id": 401, "name": "医药生物与创新药", "industry_group": "healthcare", "industry_label": "医疗", "description": "CXO/创新药/医疗器械"},
            ]}], "chains": [{"id": 401, "name": "医药生物与创新药", "industry_group": "healthcare", "industry_label": "医疗", "description": "CXO/创新药/医疗器械"}]},
            {"phase": "uncategorized", "label": "未分类", "sectors": [{"key": "consumer", "label": "消费", "chains": [
                {"id": 501, "name": "必选大消费", "industry_group": "consumer", "industry_label": "消费", "description": "白酒/家电/食品饮料"},
            ]}], "chains": [{"id": 501, "name": "必选大消费", "industry_group": "consumer", "industry_label": "消费", "description": "白酒/家电/食品饮料"}]},
        ]
        return {"source": "备灾源(本地产业链)", "groups": groups, "note": "已切换为本地 5 大经济周期产业链备灾图谱"}

    return resilience.run_with_fallback(
        "v300:chains:grouped:v2",
        [("value300", _from_v300), ("local_engine", _from_local)],
        ttl_seconds=1800,
        validate=lambda d: bool(d.get("groups")),
    )


def industry_chain_detail(chain_id: int) -> dict:
    """单条产业链图谱（含全部节点、有向边 + 关联个股实时行情报价）。"""
    local_map: dict[int, dict] = {
        101: {"name": "AI 算力与半导体", "description": "芯片设备/设计/算力光模块", "nodes": [
            {"id": 1, "parent_id": None, "node_type": "root", "node_name": "AI 算力与半导体"},
            {"id": 2, "parent_id": 1, "node_type": "stock", "node_name": "北方华创", "stock_code": "002371", "remark": "上游设备"},
            {"id": 3, "parent_id": 1, "node_type": "stock", "node_name": "中芯国际", "stock_code": "688981", "remark": "中游晶圆"},
            {"id": 4, "parent_id": 1, "node_type": "stock", "node_name": "中际旭创", "stock_code": "300308", "remark": "下游光模块"},
        ], "edges": [{"source_node_id": 1, "target_node_id": 2}, {"source_node_id": 1, "target_node_id": 3}, {"source_node_id": 1, "target_node_id": 4}]},
    }

    def _from_v300() -> dict:
        v = _v300_get(f"/api/industry-chain/detail?chain_id={chain_id}")
        d = v.get("data") or {}
        if not d:
            raise RuntimeError("产业链详情为空")
        nodes = d.get("nodes") or []
        codes = list(dict.fromkeys([str(n.get("stock_code")).strip() for n in nodes if n.get("stock_code") and len(str(n.get("stock_code")).strip()) == 6]))
        qmap: dict[str, dict] = {}
        if codes:
            try:
                qr = sources.fetch_quotes(codes[:40])
                qmap = {r["code"]: r for r in (qr.get("rows") or []) if r.get("code")}
            except Exception:
                pass
        enriched_nodes = []
        for n in nodes:
            sc = str(n.get("stock_code") or "").strip()
            q = qmap.get(sc) or {}
            enriched_nodes.append({
                **n,
                "price": q.get("price"),
                "change_pct": q.get("change_pct"),
                "market_cap": q.get("market_cap"),
                "pe": q.get("pe"),
            })
        return {"source": "value300", **d, "nodes": enriched_nodes}

    def _from_local() -> dict:
        d = local_map.get(chain_id) or next(iter(local_map.values()))
        return {"source": "备灾源(本地图谱)", "id": chain_id, **d}

    return resilience.run_with_fallback(
        f"v300:chain:v2:{chain_id}",
        [("value300", _from_v300), ("local_engine", _from_local)],
        ttl_seconds=600,
    )


# ================================================================
# 5. 财经早餐 / 7×24 快讯 / 投研文章与博客
# ================================================================

def cjzc_breakfast() -> dict:
    """财经早餐全景（全盘涨跌分布 + 近20日涨停趋势 + 明天炒什么 + 早报精选 + 投资日历）。"""
    def _from_v300() -> dict:
        out: dict[str, Any] = {"source": "value300"}
        try:
            out["distribution"] = (_v300_get("/api/tools/market-distribution", timeout=6).get("data") or {})
        except Exception:
            out["distribution"] = {}
        try:
            out["zt_trend"] = (_v300_get("/api/macro/stock-zt-review/trend", timeout=6).get("data") or [])
        except Exception:
            out["zt_trend"] = []
        try:
            out["tomorrow_focus"] = ((_v300_get("/api/tools/tomorrow-focus", timeout=6).get("data") or {}).get("dates") or [])
        except Exception:
            out["tomorrow_focus"] = []
        try:
            out["calendar"] = (_v300_get("/api/tools/invest-calendar", timeout=6).get("data") or {})
        except Exception:
            out["calendar"] = {}
        try:
            raw_el = ((_v300_get("/api/tools/cjzc-news", timeout=6).get("data") or {}).get("elements") or [])
            posts = []
            for el in raw_el[:12]:
                for item in (el.get("data") or []):
                    if isinstance(item, dict):
                        posts.append({
                            "title": item.get("title") or item.get("summary") or "财经早餐精选",
                            "summary": item.get("summary") or item.get("content") or "",
                            "time": item.get("showTime") or item.get("createTime") or "",
                            "imgs": (item.get("imgs") or [])[:3],
                        })
            out["posts"] = posts[:15]
        except Exception:
            out["posts"] = []
        if not (out["distribution"] or out["zt_trend"] or out["tomorrow_focus"] or out["posts"]):
            raise RuntimeError("财经早餐数据全空")
        return out

    def _fallback() -> dict:
        nf = news_feed(20)
        return {
            "source": f"备灾源({nf.get('source')})",
            "distribution": {}, "zt_trend": [], "tomorrow_focus": [], "calendar": {},
            "posts": [{"title": x["title"], "summary": x["summary"], "time": x["time"], "imgs": []} for x in (nf.get("breakfast") or [])],
        }

    return resilience.run_with_fallback(
        "v300:cjzc_breakfast:v1",
        [("value300", _from_v300), ("eastmoney", _fallback)],
        ttl_seconds=180,
    )


def articles_and_blogs(limit: int = 30) -> dict:
    """投研深度文章与量化策略博客（value300 `/api/articles/list` + `/api/blogs` → 快讯备灾）。"""
    def _from_v300() -> dict:
        arts = []
        blogs = []
        try:
            a = _v300_get(f"/api/articles/list?page=1&page_size={limit}", timeout=6)
            arts = a.get("data") or []
        except Exception:
            pass
        try:
            b = _v300_get("/api/blogs", timeout=6)
            blogs = b.get("data") or []
        except Exception:
            pass
        if not arts and not blogs:
            raise RuntimeError("文章与博客为空")
        return {"source": "value300", "articles": arts, "blogs": blogs}

    def _fallback() -> dict:
        nf = news_feed(limit)
        return {"source": f"备灾源({nf.get('source')})", "articles": [{"id": x["id"], "title": x["title"], "created_at": x["time"]} for x in nf.get("items") or []], "blogs": []}

    return resilience.run_with_fallback("v300:articles_blogs:v1", [("value300", _from_v300), ("eastmoney", _fallback)], ttl_seconds=300)


def news_feed(limit: int = 30) -> dict:
    """7×24 财经资讯快讯（东财快讯 → 新浪滚动快讯备灾 + DuckDB 缓存）。"""
    def _from_em() -> dict:
        j = _get_json(
            "https://np-listapi.eastmoney.com/comm/web/getFastNewsList",
            {"client": "web", "biz": "web_724", "fastColumn": "102", "sortEnd": "", "pageSize": str(limit), "req_trace": "1"},
            "eastmoney",
        )
        raw = ((j.get("data") or {}).get("fastNewsList") or [])
        items = [
            {
                "id": str(x.get("code") or x.get("showTime") or i),
                "time": str(x.get("showTime") or ""),
                "title": str(x.get("title") or "").strip(),
                "summary": str(x.get("summary") or "").strip(),
                "is_breakfast": "早餐" in str(x.get("title") or "") or "早报" in str(x.get("title") or ""),
            }
            for i, x in enumerate(raw) if isinstance(x, dict)
        ]
        if not items:
            raise RuntimeError("东财快讯为空")
        bf = [it for it in items if it["is_breakfast"]][:3] or items[:3]
        return {"source": "eastmoney", "breakfast": bf, "items": items, "count": len(items)}

    def _from_sina() -> dict:
        j = _get_json(
            "https://feed.mix.sina.com.cn/api/roll/get",
            {"pageid": "153", "lid": "2516", "k": "", "num": str(limit), "page": "1"},
            "sina",
        )
        raw = ((j.get("result") or {}).get("data") or [])
        items = []
        for i, x in enumerate(raw):
            if not isinstance(x, dict):
                continue
            ctime = x.get("ctime")
            t_str = ""
            if ctime:
                try:
                    t_str = datetime.fromtimestamp(int(ctime), BJ).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    pass
            items.append({
                "id": str(x.get("docid") or i),
                "time": t_str,
                "title": str(x.get("title") or "").strip(),
                "summary": str(x.get("intro") or "").strip(),
                "is_breakfast": "早餐" in str(x.get("title") or "") or "早报" in str(x.get("title") or ""),
            })
        if not items:
            raise RuntimeError("新浪快讯为空")
        bf = [it for it in items if it["is_breakfast"]][:3] or items[:3]
        return {"source": "备灾源(sina)", "breakfast": bf, "items": items, "count": len(items)}

    return resilience.run_with_fallback(
        f"v300:news:{limit}",
        [("eastmoney", _from_em), ("sina", _from_sina)],
        ttl_seconds=120,
        validate=lambda d: bool(d.get("items")),
    )


# ================================================================
# 6. 原样透传代理 + 后台预热（前端 1:1 复刻站点前端逻辑所用）
# ================================================================

RAW_ALLOW = (
    "/api/macro/", "/api/tools/", "/api/etfs", "/api/funds", "/api/stocks", "/api/hk-stocks",
    "/api/us-stocks", "/api/a-stocks", "/api/industry-chain", "/api/industry/", "/api/lofs",
    "/api/cb/", "/api/blogs", "/api/articles", "/api/market/", "/api/stock/detail",
)

# 后台预热：开机后并发拉取，2~3秒内把核心行情/宏观/工具箱/产业链/资讯全量装入内存+DuckDB
WARM_PATHS: list[str] = [
    "/api/macro/market-valuation/history?limit=750", "/api/macro/market-valuation/history?limit=2500",
    "/api/macro/market-valuation/forecast-signal",
    "/api/macro/equity-bond-spread/history?limit=750", "/api/macro/equity-bond-spread/history?limit=2500",
    "/api/macro/us-stock-cycle/data", "/api/macro/us-stock-cycle/price-forecast?months=12",
    "/api/macro/gold-analysis/monthly-summary", "/api/macro/gold-analysis/price-forecast",
    "/api/macro/economic-cycle/data?limit=360", "/api/macro/economic-operation/monthly-summary",
    "/api/macro/economic-operation/hs300", "/api/macro/three-engines/data",
    "/api/macro/house-price/latest", "/api/tools/ai-macro", "/api/tools/ai-house",
    "/api/etfs/industry-breadth", "/api/tools/margin-trading", "/api/tools/hot-stocks",
    "/api/tools/social-security?page=1&page_size=30&type=all", "/api/tools/social-security/types",
    "/api/tools/ai-stock-pick", "/api/tools/investment-opportunity", "/api/macro/all-weather/strategy",
    "/api/macro/hs300-strategy/strategy", "/api/tools/model-benchmark", "/api/tools/map-markers",
    "/api/tools/map-markers/layers", "/api/tools/geopolitical-conflicts",
    "/api/macro/sentiment/history?symbol=510300", "/api/macro/sentiment/fflow?symbol=510300",
    "/api/macro/margin-trading/history", "/api/lofs", "/api/cb/realtime",
    "/api/industry-chain/grouped", "/api/etfs/list?page=1&page_size=100",
    "/api/stocks/industries", "/api/hk-stocks?page=1&page_size=100", "/api/us-stocks?page=1&page_size=100",
    "/api/funds/all?page=1&page_size=100",
    "/api/tools/cjzc-news", "/api/tools/market-distribution", "/api/macro/stock-zt-review/trend",
    "/api/tools/tomorrow-focus", "/api/tools/invest-calendar", "/api/blogs", "/api/articles/list?page=1&page_size=30",
    "/api/a-stocks/heatmap", "/api/etfs/heatmap", "/api/hk-stocks/heatmap", "/api/us-stocks/heatmap",
]

_MEM_RAW: dict[str, tuple[float, Any, str | None]] = {}
_MEM_LOCK = __import__("threading").Lock()
_SWR_INFLIGHT: set[str] = set()


def _raw_key(path: str, params: dict[str, Any] | None) -> str:
    items = sorted((str(k), str(v)) for k, v in (params or {}).items() if v not in (None, ""))
    q = "&".join(f"{k}={v}" for k, v in items)
    return f"raw:{path}?{q}" if q else f"raw:{path}"


def _shrink_payload(path: str, data: Any) -> Any:
    """对 /api/funds/all 等超大列表裁剪到前 600 条，体积从 8.3MB 降到 ~180KB，秒传前端。"""
    if path == "/api/funds/all" and isinstance(data, dict):
        d = data.get("data")
        if isinstance(d, dict) and isinstance(d.get("data"), list) and len(d["data"]) > 600:
            return {**data, "data": {**d, "data": d["data"][:600]}}
    return data


def _fetch_upstream(path: str, params: dict[str, Any] | None, key: str) -> Any:
    import time as _t
    qs = "&".join(f"{k}={v}" for k, v in (params or {}).items() if v not in (None, ""))
    url = f"{V300_BASE}{path}" + (f"?{qs}" if qs else "")
    last: Exception | None = None
    for _ in range(2):
        t0 = _t.perf_counter()
        try:
            r = _http_get(url, headers={"User-Agent": sources.UA, "Referer": f"{V300_BASE}/"}, timeout=15)
            if r.status_code == 200:
                data = _shrink_payload(path, r.json())
                resilience.record_success("value300", (_t.perf_counter() - t0) * 1000.0)
                now_s = datetime.now(BJ).isoformat(timespec="seconds")
                with _MEM_LOCK:
                    _MEM_RAW[key] = (_t.time(), data, now_s)
                resilience.cache_save(key, data, "value300")
                return data
            last = RuntimeError(f"HTTP {r.status_code}")
            if r.status_code in (401, 403, 404):
                break
        except Exception as e:  # noqa: BLE001
            last = e
    resilience.record_failure("value300", str(last))
    raise RuntimeError(f"数据上游暂不可用：{resilience.clean_err(last)}")


def _trigger_swr(path: str, params: dict[str, Any] | None, key: str) -> None:
    import threading
    with _MEM_LOCK:
        if key in _SWR_INFLIGHT:
            return
        _SWR_INFLIGHT.add(key)

    def _job() -> None:
        try:
            _fetch_upstream(path, params, key)
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _MEM_LOCK:
                _SWR_INFLIGHT.discard(key)

    threading.Thread(target=_job, daemon=True).start()


def raw_proxy(path: str, params: dict[str, Any] | None = None, ttl_seconds: int = 600, force: bool = False) -> Any:
    """透传 value300 原始 JSON（L1 内存热缓存 + L2 DuckDB + SWR 后台无感刷新）。

    只要本地已有缓存，立即 0ms 返回，过期则在后台静默刷新，彻底消灭桌面端切换卡顿。
    """
    import time as _t
    if not path.startswith("/") or ".." in path or not any(path.startswith(p) for p in RAW_ALLOW):
        raise ValueError("path 不在允许范围内")
    key = _raw_key(path, params)
    if not force:
        with _MEM_LOCK:
            mem = _MEM_RAW.get(key)
        if mem is not None:
            ts, payload, c_time = mem
            age = _t.time() - ts
            if age <= ttl_seconds:
                return _with_meta(payload, "cache", c_time, False)
            _trigger_swr(path, params, key)
            return _with_meta(payload, "cache", c_time, True)

        cached = resilience.cache_load(key)
        if cached is not None:
            payload, _, c_time = cached
            payload = _shrink_payload(path, payload)
            with _MEM_LOCK:
                _MEM_RAW[key] = (_t.time() - ttl_seconds * 0.5, payload, c_time)
            try:
                age = (datetime.now(BJ) - datetime.fromisoformat(c_time or "")).total_seconds()
            except Exception:
                age = ttl_seconds + 1
            if age > ttl_seconds:
                _trigger_swr(path, params, key)
                return _with_meta(payload, "cache", c_time, True)
            return _with_meta(payload, "cache", c_time, False)

    try:
        data = _fetch_upstream(path, params, key)
        return _with_meta(data, "value300", None, False)
    except RuntimeError:
        cached = resilience.cache_load(key)
        if cached is not None:
            return _with_meta(cached[0], "cache", cached[2], True)
        raise


def _with_meta(payload: Any, src: str, cached_at: str | None, stale: bool) -> Any:
    if isinstance(payload, dict):
        return {**payload, "_meta": {"source": src, "cached_at": cached_at, "stale": stale}}
    return payload


def warm_cache_loop(stop: "threading.Event | None" = None, interval_s: int = 1200) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor
    ev = stop or threading.Event()
    first = True
    while not ev.is_set():
        def _warm_one(p: str) -> None:
            if ev.is_set():
                return
            try:
                path, _, q = p.partition("?")
                params = dict(x.split("=", 1) for x in q.split("&") if "=" in x)
                raw_proxy(path, params, ttl_seconds=600, force=not first)
            except Exception:  # noqa: BLE001
                pass

        ex = ThreadPoolExecutor(max_workers=8)
        try:
            list(ex.map(_warm_one, WARM_PATHS))
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        first = False
        ev.wait(interval_s)
