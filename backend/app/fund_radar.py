"""基金雷达 & ETF 资金深度引擎（洞见财富 App 核心能力桌面级升级）。

包含五大能力：
1. 板块 ↔ 场内 ETF 映射（SECTOR_ETF_MAP）
2. ETF 情绪周期（二级市场价格 + 主力资金流同轴对齐）与 ETF 申赎（一级市场份额变动）
3. 四大基金技术扫描（拐点 / 趋势 / 量势 / 背离 MACD），并发 + 本地日K缓存
4. 活跃榜 & 溢价机会（场内 ETF/LOF/QDII 折溢价雷达）
5. 额度宝（全量 QDII 单日申购限额监控 + DuckDB 每日快照异动比对）

数据铁律：
- 缺失 = None，绝不补 0；
- 暂停申购时源返回的 MAXSG 无效，effective_max_amount 必须为 None；
- 二级市场主力净流入 ≠ 一级市场份额申赎，接口与文案均明确标明口径。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import math
import re
import time
from typing import Any

import requests

from . import indicators as ind
from . import sources
from .sources import SourceError, _get_json, _num, fetch_kline_daily

BJ = timezone(timedelta(hours=8))

# ---------------------------------------------------------------- 1. 板块 ↔ 场内 ETF 映射

SECTOR_ETF_MAP: dict[str, list[dict[str, str]]] = {
    "半导体": [{"code": "512480", "name": "半导体ETF"}, {"code": "588200", "name": "科创芯片ETF"}],
    "芯片": [{"code": "588200", "name": "科创芯片ETF"}, {"code": "159995", "name": "芯片ETF"}],
    "人工智能": [{"code": "515070", "name": "人工智能AIETF"}, {"code": "159819", "name": "人工智能ETF"}],
    "软件": [{"code": "515230", "name": "软件ETF"}, {"code": "159852", "name": "软件ETF"}],
    "计算机": [{"code": "512720", "name": "计算机ETF"}, {"code": "515230", "name": "软件ETF"}],
    "通信": [{"code": "515880", "name": "通信ETF"}, {"code": "515050", "name": "5GETF"}],
    "消费电子": [{"code": "159732", "name": "消费电子ETF"}, {"code": "515000", "name": "科技ETF"}],
    "医药": [{"code": "512010", "name": "医药ETF"}, {"code": "159992", "name": "创新药ETF"}],
    "医疗": [{"code": "512170", "name": "医疗ETF"}, {"code": "512010", "name": "医药ETF"}],
    "创新药": [{"code": "159992", "name": "创新药ETF"}, {"code": "513120", "name": "港股创新药ETF"}],
    "白酒": [{"code": "512690", "name": "酒ETF"}, {"code": "159928", "name": "消费ETF"}],
    "食品饮料": [{"code": "159928", "name": "消费ETF"}, {"code": "515170", "name": "食品饮料ETF"}],
    "酿酒": [{"code": "512690", "name": "酒ETF"}],
    "银行": [{"code": "512800", "name": "银行ETF"}, {"code": "515020", "name": "华夏银行ETF"}],
    "证券": [{"code": "512880", "name": "证券ETF"}, {"code": "512000", "name": "券商ETF"}],
    "保险": [{"code": "512070", "name": "证券保险ETF"}],
    "房地产": [{"code": "512200", "name": "房地产ETF"}],
    "新能源": [{"code": "516160", "name": "新能源ETF"}, {"code": "159755", "name": "电池ETF"}],
    "光伏": [{"code": "515790", "name": "光伏ETF"}],
    "电池": [{"code": "159755", "name": "电池ETF"}, {"code": "515030", "name": "新能源车ETF"}],
    "汽车": [{"code": "515030", "name": "新能源车ETF"}, {"code": "516110", "name": "汽车ETF"}],
    "军工": [{"code": "512660", "name": "军工ETF"}, {"code": "512710", "name": "军工龙头ETF"}],
    "航天": [{"code": "512660", "name": "军工ETF"}],
    "有色金属": [{"code": "512400", "name": "有色金属ETF"}, {"code": "518880", "name": "黄金ETF"}],
    "贵金属": [{"code": "518880", "name": "黄金ETF"}, {"code": "517520", "name": "黄金股ETF"}],
    "煤炭": [{"code": "515220", "name": "煤炭ETF"}],
    "电力": [{"code": "561560", "name": "电力ETF"}, {"code": "159611", "name": "电力ETF"}],
    "石油": [{"code": "561360", "name": "石油ETF"}, {"code": "159930", "name": "能源ETF"}],
    "红利": [{"code": "510880", "name": "红利ETF"}, {"code": "512890", "name": "红利低波ETF"}],
    "传媒": [{"code": "512980", "name": "传媒ETF"}, {"code": "159869", "name": "游戏ETF"}],
    "游戏": [{"code": "159869", "name": "游戏ETF"}, {"code": "512980", "name": "传媒ETF"}],
    "机器人": [{"code": "562500", "name": "机器人ETF"}, {"code": "159770", "name": "机器人ETF"}],
    "钢铁": [{"code": "515210", "name": "钢铁ETF"}],
    "化工": [{"code": "516020", "name": "化工ETF"}],
    "基建": [{"code": "516970", "name": "基建50ETF"}],
    "家电": [{"code": "159996", "name": "家电ETF"}],
    "互联网": [{"code": "513050", "name": "中概互联网ETF"}, {"code": "513330", "name": "恒生互联网ETF"}],
}


def sector_etfs_for(sector_name: str) -> list[dict[str, str]]:
    """根据板块名匹配核心场内 ETF（最长关键字优先）。"""
    if not sector_name:
        return []
    if sector_name in SECTOR_ETF_MAP:
        return SECTOR_ETF_MAP[sector_name]
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    for kw in sorted(SECTOR_ETF_MAP.keys(), key=len, reverse=True):
        if kw in sector_name:
            for item in SECTOR_ETF_MAP[kw]:
                if item["code"] not in seen:
                    seen.add(item["code"])
                    hits.append(item)
    return hits[:3]


# ---------------------------------------------------------------- 2. ETF 情绪周期 & ETF 一级申赎

PRESET_SENTIMENT_ETFS: list[dict[str, str]] = [
    {"code": "510300", "market": "sh", "name": "沪深300ETF"},
    {"code": "588000", "market": "sh", "name": "科创50ETF"},
    {"code": "159941", "market": "sz", "name": "纳指ETF"},
    {"code": "518880", "market": "sh", "name": "黄金ETF"},
    {"code": "510050", "market": "sh", "name": "上证50ETF"},
    {"code": "510500", "market": "sh", "name": "中证500ETF"},
]


def _market_of_etf(code: str) -> str:
    return "sh" if code.startswith(("5", "6")) else "sz"


def etf_sentiment_cycle(code: str = "510300", days: int = 120) -> dict:
    """ETF 情绪周期：日K价格 + 二级市场主力净流入同轴对齐。

    口径说明：副图资金流为二级市场主力净流入，不等同于一级市场份额申赎。
    """
    code = code.strip()
    mkt = _market_of_etf(code)
    krows, ksrc = fetch_kline_daily(code, mkt, limit=max(days + 60, 180))
    if not krows:
        raise SourceError(f"取不到 {code} 日K")

    # 多级备灾获取二级主力资金流：东财 push2his → 多多量化 value300 → 新浪资金流 → DuckDB 持久化快照
    from . import resilience
    flow_map: dict[str, float] = {}
    flow_error: str | None = None
    flow_src_label = "eastmoney"
    flow_cache_key = f"radar:etf_fflow:{code}"
    try:
        secid = f"{1 if mkt == 'sh' else 0}.{code}"
        t0 = time.perf_counter()
        j = _get_json(
            "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
            {
                "lmt": str(min(days, 180)),
                "klt": "101",
                "secid": secid,
                "fields1": "f1,f2,f3,f7",
                "fields2": "f51,f52,f53,f54,f55,f56",
            },
            "eastmoney",
        )
        klines = (j.get("data") or {}).get("klines") or []
        for line in klines:
            parts = str(line).split(",")
            if len(parts) >= 2:
                v = _num(parts[1])
                if v is not None:
                    flow_map[parts[0]] = round(v / 1e8, 4)
        if not flow_map:
            raise RuntimeError("东财资金流返回空集")
        resilience.record_success("eastmoney", (time.perf_counter() - t0) * 1000.0)
        resilience.cache_save(flow_cache_key, flow_map, "eastmoney")
    except Exception as e1:
        resilience.record_failure("eastmoney", str(e1))
        # 备灾源 1：value300 /api/macro/sentiment/fflow
        try:
            t0 = time.perf_counter()
            r_v = sources._http_get(
                f"https://value300.cn/api/macro/sentiment/fflow?symbol={code}",
                headers={"User-Agent": sources.UA, "Referer": "https://value300.cn/"},
                timeout=6,
            )
            if r_v.status_code == 200:
                arr = ((r_v.json().get("data") or {}).get("data") or [])
                for item in arr:
                    if isinstance(item, dict) and item.get("date") and _num(item.get("main_net_inflow")) is not None:
                        flow_map[str(item["date"])[:10]] = round(float(item["main_net_inflow"]) / 1e8, 4)
            if flow_map:
                flow_src_label = "value300"
                resilience.record_success("value300", (time.perf_counter() - t0) * 1000.0)
                resilience.cache_save(flow_cache_key, flow_map, "value300")
        except Exception as ev:
            resilience.record_failure("value300", str(ev))

        # 备灾源 2：新浪资金流
        if not flow_map:
            try:
                from . import flow as flow_mod
                sf = flow_mod.stock_flow(code, days=min(days, 60))
                for r in sf.get("rows") or []:
                    if r.get("date") and r.get("main") is not None:
                        flow_map[r["date"]] = round(float(r["main"]) / 1e8, 4)
                if flow_map:
                    flow_src_label = "sina"
                    resilience.cache_save(flow_cache_key, flow_map, "sina")
            except Exception:
                pass

        # 备灾源 3：DuckDB 持久化快照
        if not flow_map:
            cached = resilience.cache_load(flow_cache_key)
            if cached and isinstance(cached[0], dict):
                flow_map = {str(k): float(v) for k, v in cached[0].items() if v is not None}
                flow_src_label = f"快照({cached[1] or 'cache'})"

        if not flow_map:
            flow_error = f"二级资金流暂未就绪（{resilience.clean_err(e1)}）"

    closes = [r.close for r in krows]
    ma5 = ind.sma(closes, 5)
    ma20 = ind.sma(closes, 20)
    ma60 = ind.sma(closes, 60)

    series = []
    start_idx = max(0, len(krows) - days)
    for i in range(start_idx, len(krows)):
        r = krows[i]
        series.append({
            "date": r.date,
            "close": round(r.close, 4) if r.close is not None else None,
            "volume": r.volume,
            "amount": r.amount,
            "ma5": round(ma5[i], 4) if ma5[i] is not None else None,
            "ma20": round(ma20[i], 4) if ma20[i] is not None else None,
            "ma60": round(ma60[i], 4) if ma60[i] is not None else None,
            "main_net_yi": flow_map.get(r.date),
        })

    flow_vals = [x["main_net_yi"] for x in series if x["main_net_yi"] is not None]
    sum_5d = round(sum(flow_vals[-5:]), 3) if len(flow_vals) >= 1 else None
    sum_20d = round(sum(flow_vals[-20:]), 3) if len(flow_vals) >= 1 else None

    preset_name = next((p["name"] for p in PRESET_SENTIMENT_ETFS if p["code"] == code), code)
    return {
        "code": code,
        "market": mkt,
        "name": preset_name,
        "source": ksrc,
        "presets": PRESET_SENTIMENT_ETFS,
        "days": len(series),
        "sum_5d_yi": sum_5d,
        "sum_20d_yi": sum_20d,
        "flow_error": flow_error,
        "series": series,
        "note": "副图为二级市场主力净流入（亿元），非一级市场申购份额变化；二者不可互相替代。",
    }


#: 宽基/汇金重点观察篮子（仅作整体申赎观察，不冒充官方持仓归因）
SHARE_FLOW_BASKETS: dict[str, list[dict[str, str]]] = {
    "broad": [
        {"code": "510300", "name": "华泰柏瑞沪深300ETF"},
        {"code": "510310", "name": "易方达沪深300ETF"},
        {"code": "510330", "name": "华夏沪深300ETF"},
        {"code": "159919", "name": "嘉实沪深300ETF"},
        {"code": "510050", "name": "华夏上证50ETF"},
        {"code": "510500", "name": "南方中证500ETF"},
        {"code": "512100", "name": "南方中证1000ETF"},
        {"code": "588000", "name": "华夏科创50ETF"},
        {"code": "159915", "name": "易方达创业板ETF"},
    ],
    "huijin_watch": [
        {"code": "510300", "name": "华泰柏瑞沪深300ETF"},
        {"code": "510310", "name": "易方达沪深300ETF"},
        {"code": "510330", "name": "华夏沪深300ETF"},
        {"code": "159919", "name": "嘉实沪深300ETF"},
    ],
}


def etf_share_flow(bucket: str = "broad") -> dict:
    """ETF 一级市场规模与份额概览（东财现价 + 份额 + 成交额 + 估算资金净流）。

    口径诚实：盘中实时份额不存在，交易所官方为 T+1 早间口径；
    「汇金观察篮子」仅反映这 4 只沪深300ETF 的整体份额与规模，不代表汇金单方归因。
    """
    basket = SHARE_FLOW_BASKETS.get(bucket) or SHARE_FLOW_BASKETS["broad"]
    secids = ",".join(f"{1 if _market_of_etf(x['code']) == 'sh' else 0}.{x['code']}" for x in basket)
    rows: list[dict] = []
    err: str | None = None
    try:
        j = _get_json(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            {
                "fltt": "2", "invt": "2",
                "fields": "f2,f3,f5,f6,f8,f12,f14,f20,f62,f84",
                "secids": secids,
            },
            "eastmoney",
        )
        diff = (j.get("data") or {}).get("diff") or []
        by_code = {str(x.get("f12") or ""): x for x in diff if isinstance(x, dict)}
        for item in basket:
            raw = by_code.get(item["code"]) or {}
            price = _num(raw.get("f2"))
            shares = _num(raw.get("f84"))  # 总份额（份）
            mv = _num(raw.get("f20"))      # 总市值/规模（元）
            if mv is None and price is not None and shares is not None:
                mv = price * shares
            rows.append({
                "code": item["code"],
                "name": str(raw.get("f14") or item["name"]),
                "price": price,
                "change_pct": _num(raw.get("f3")),
                "amount_yi": round(_num(raw.get("f6")) / 1e8, 3) if _num(raw.get("f6")) is not None else None,
                "turnover_rate": _num(raw.get("f8")),
                "main_net_yi": round(_num(raw.get("f62")) / 1e8, 3) if _num(raw.get("f62")) is not None else None,
                "shares_yi": round(shares / 1e8, 2) if shares is not None else None,
                "scale_yi": round(mv / 1e8, 2) if mv is not None else None,
            })
    except Exception as e:
        err = f"东财份额端点暂不可用（已降级为兜底行情，暂缺份额与主力净流）：{e}"
        try:
            q = sources.fetch_quotes([f"{_market_of_etf(x['code'])}{x['code']}" for x in basket])
            qmap = {r["code"]: r for r in (q.get("rows") or [])}
            for item in basket:
                qr = qmap.get(item["code"]) or {}
                amt = _num(qr.get("amount"))
                rows.append({
                    "code": item["code"],
                    "name": qr.get("name") or item["name"],
                    "price": _num(qr.get("price")),
                    "change_pct": _num(qr.get("change_pct")),
                    "amount_yi": round(amt / 1e8, 3) if amt is not None else None,
                    "turnover_rate": _num(qr.get("turnover")),
                    "main_net_yi": None,
                    "shares_yi": None,
                    "scale_yi": None,
                })
        except Exception:
            pass

    total_scale = round(sum(r["scale_yi"] for r in rows if r["scale_yi"] is not None), 2) if rows else None
    total_main = round(sum(r["main_net_yi"] for r in rows if r["main_net_yi"] is not None), 3) if rows else None
    return {
        "bucket": bucket,
        "rows": rows,
        "total_scale_yi": total_scale,
        "total_main_net_yi": total_main,
        "error": err,
        "note": (
            "交易所官方 ETF 份额为 T+1 日口径，盘中不存在实时份额；"
            "「汇金观察篮子」反映这 4 只沪深300ETF 整体规模与流向，不是汇金官方持仓归因。"
        ),
    }


# ---------------------------------------------------------------- 3. 四大基金技术扫描

def _eval_inflection(closes: list[float], highs: list[float], lows: list[float]) -> dict | None:
    """拐点扫描（动能超跌企稳/拐头向上，对齐 App 动能判据）。"""
    if len(closes) < 35:
        return None
    rsi14 = ind.rsi(closes, 14)
    k, d, j = ind.kdj(highs, lows, closes)
    ma5 = ind.sma(closes, 5)
    ma20 = ind.sma(closes, 20)
    i = len(closes) - 1
    if None in (rsi14[i], rsi14[i - 1], k[i], d[i], k[i - 1], d[i - 1], ma5[i], ma20[i]):
        return None
    # 条件：处于中低位（RSI < 55 或 K < 50），出现 K 上穿 D 或 RSI 拐头向上且收盘站上 MA5
    kd_turn = k[i] > d[i] and k[i - 1] <= d[i - 1] and k[i] < 65
    rsi_turn = rsi14[i - 1] < 42 and rsi14[i] > rsi14[i - 1] + 2.0 and closes[i] >= ma5[i]
    if not (kd_turn or rsi_turn):
        return None
    reason = []
    if kd_turn:
        reason.append(f"KD低位金叉(K={k[i]:.1f})")
    if rsi_turn:
        reason.append(f"动能拐头(RSI {rsi14[i-1]:.1f}→{rsi14[i]:.1f})")
    ret20 = (closes[i] / closes[i - 20] - 1) * 100 if closes[i - 20] else None
    return {
        "signal": "拐点向上",
        "reason": " · ".join(reason),
        "score": round((50 - min(k[i], 50)) + (rsi14[i] - rsi14[i - 1]) * 2, 1),
        "strategy_key": "kdj_golden",
        "ret20_pct": round(ret20, 2) if ret20 is not None else None,
        "metric": f"K={k[i]:.1f} / RSI={rsi14[i]:.1f}",
    }


def _eval_trend(closes: list[float], opens: list[float], min_run: int = 2) -> dict | None:
    """趋势扫描：连续 R 根站上 MA20 且 MA5 > MA20 且收盘抬升（参数 R 可调）。"""
    if len(closes) < 30:
        return None
    ma5 = ind.sma(closes, 5)
    ma20 = ind.sma(closes, 20)
    i = len(closes) - 1
    if ma5[i] is None or ma20[i] is None:
        return None
    run = 0
    for idx in range(i, max(19, i - 15), -1):
        if ma5[idx] is None or ma20[idx] is None:
            break
        if closes[idx] > ma20[idx] and ma5[idx] > ma20[idx] and closes[idx] >= closes[idx - 1]:
            run += 1
        else:
            break
    if run < min_run:
        return None
    ret20 = (closes[i] / closes[i - 20] - 1) * 100 if closes[i - 20] else None
    return {
        "signal": f"趋势连强 {run} 日",
        "reason": f"连续 {run} 日站上 MA20 且 MA5>MA20 推升",
        "score": round(run * 10 + (closes[i] / ma20[i] - 1) * 100, 1),
        "strategy_key": "ma_cross",
        "run_days": run,
        "ret20_pct": round(ret20, 2) if ret20 is not None else None,
        "metric": f"连续 {run} 根 · 偏离MA20 {(closes[i]/ma20[i]-1)*100:+.1f}%",
    }


def _eval_volume(closes: list[float], opens: list[float], vols: list[float | None],
                 min_run: int = 3) -> dict | None:
    """量势扫描：连续 P 根放量紫柱（当日量 ≥ 20日均量×1.25 且收阳/不跌，参数 P 可调）。"""
    if len(closes) < 30:
        return None
    v_clean = [float(v) if v is not None else 0.0 for v in vols]
    i = len(closes) - 1
    run = 0
    last_vr = None
    for idx in range(i, max(20, i - 12), -1):
        base = sum(v_clean[idx - 20:idx]) / 20.0
        if base <= 0:
            break
        vr = v_clean[idx] / base
        if idx == i:
            last_vr = vr
        bullish = closes[idx] >= opens[idx] or closes[idx] >= closes[idx - 1]
        if vr >= 1.25 and bullish:
            run += 1
        else:
            break
    if run < min_run:
        return None
    ret20 = (closes[i] / closes[i - 20] - 1) * 100 if closes[i - 20] else None
    return {
        "signal": f"量势紫柱 ×{run}",
        "reason": f"连续 {run} 日放量（当日量比 {last_vr:.2f}×）",
        "score": round(run * 15 + (last_vr or 1.0) * 10, 1),
        "strategy_key": "volume_breakout",
        "run_days": run,
        "ret20_pct": round(ret20, 2) if ret20 is not None else None,
        "metric": f"连续 {run} 紫柱 · 量比 {last_vr:.2f}×",
    }


def _eval_macd(closes: list[float], lows: list[float], highs: list[float]) -> dict | None:
    """背离扫描（通达信经典 MACD：底背离 / 顶背离 / 零轴上金叉 / 绿柱翻红）。"""
    if len(closes) < 50:
        return None
    dif, dea, hist = ind.macd(closes)
    i = len(closes) - 1
    if None in (dif[i], dea[i], dif[i - 1], dea[i - 1], hist[i], hist[i - 1]):
        return None

    # 1. 底背离：近 15 日出现价格低点 <= 前 15~45 日最低价，但对应绿柱峰值未创新低
    win_recent = slice(i - 14, i + 1)
    win_prev = slice(i - 45, i - 14)
    min_low_r = min(lows[win_recent])
    min_low_p = min(lows[win_prev])
    min_hist_r = min(h for h in hist[win_recent] if h is not None)
    min_hist_p = min(h for h in hist[win_prev] if h is not None)

    ret20 = (closes[i] / closes[i - 20] - 1) * 100 if closes[i - 20] else None

    if min_low_r <= min_low_p * 1.005 and min_hist_p < 0 and min_hist_r > min_hist_p * 0.78 and hist[i] > hist[i - 1]:
        return {
            "signal": "MACD 底背离",
            "reason": f"价格新低但绿柱缩短({min_hist_p:.4f}→{min_hist_r:.4f})",
            "score": 95.0,
            "strategy_key": "macd_cross",
            "ret20_pct": round(ret20, 2) if ret20 is not None else None,
            "metric": f"DIF={dif[i]:.4f} · 柱={hist[i]:.4f}",
        }
    # 2. 零轴上金叉
    if dif[i] > dea[i] and dif[i - 1] <= dea[i - 1] and dif[i] > 0:
        return {
            "signal": "零轴上金叉",
            "reason": f"DIF({dif[i]:.4f}) 上穿 DEA({dea[i]:.4f}) 且位于零轴上方",
            "score": 82.0,
            "strategy_key": "macd_cross",
            "ret20_pct": round(ret20, 2) if ret20 is not None else None,
            "metric": f"DIF={dif[i]:.4f} · 柱={hist[i]:.4f}",
        }
    # 3. 绿柱翻红
    if hist[i - 1] <= 0 < hist[i]:
        return {
            "signal": "绿柱翻红",
            "reason": f"MACD 柱由负转正({hist[i-1]:.4f}→{hist[i]:.4f})",
            "score": 70.0,
            "strategy_key": "macd_cross",
            "ret20_pct": round(ret20, 2) if ret20 is not None else None,
            "metric": f"DIF={dif[i]:.4f} · 柱={hist[i]:.4f}",
        }
    return None


def scan_funds(
    mode: str = "inflection",
    scope: str = "etf_active",
    min_run: int | None = None,
    limit: int = 40,
    watchlist_items: list[dict] | None = None,
) -> dict:
    """并发扫描基金池（拐点 / 趋势 / 量势 / 背离 MACD）。

    scope:
      - etf_active: 场内活跃 ETF/LOF Top 80（按成交额）
      - etf_all: 场内流动性合格 ETF/LOF Top 160
      - watchlist: 用户自选池内标的
    """
    if mode not in ("inflection", "trend", "volume", "macd"):
        raise ValueError(f"不支持的扫描模式：{mode}")

    targets: list[dict] = []
    if scope == "watchlist":
        for w in (watchlist_items or []):
            if w.get("market") in ("sh", "sz"):
                targets.append({
                    "code": w["code"], "market": w["market"],
                    "name": w.get("name") or w["code"],
                    "price": None, "change_pct": None, "amount": None,
                })
    else:
        pool_n = 160 if scope == "etf_all" else 80
        blk = sources.funds_block(limit=pool_n)
        for r in blk.get("rows") or []:
            code = str(r.get("code") or "")
            if len(code) == 6:
                targets.append({
                    "code": code,
                    "market": _market_of_etf(code),
                    "name": r.get("name") or code,
                    "price": r.get("price"),
                    "change_pct": r.get("change_pct"),
                    "amount": r.get("amount"),
                })

    def _scan_one(t: dict) -> dict | None:
        krows, src = fetch_kline_daily(t["code"], t["market"], limit=90)
        if not krows or len(krows) < 35:
            return None
        closes = [r.close for r in krows if r.close is not None]
        opens = [r.open if r.open is not None else r.close for r in krows if r.close is not None]
        highs = [r.high if r.high is not None else r.close for r in krows if r.close is not None]
        lows = [r.low if r.low is not None else r.close for r in krows if r.close is not None]
        vols = [r.volume for r in krows if r.close is not None]
        if len(closes) < 35:
            return None

        if mode == "inflection":
            hit = _eval_inflection(closes, highs, lows)
        elif mode == "trend":
            hit = _eval_trend(closes, opens, min_run=min_run or 2)
        elif mode == "volume":
            hit = _eval_volume(closes, opens, vols, min_run=min_run or 3)
        else:
            hit = _eval_macd(closes, lows, highs)
        if not hit:
            return None
        last_close = closes[-1]
        prev_close = closes[-2] if len(closes) >= 2 else None
        chg = t["change_pct"]
        if chg is None and prev_close:
            chg = round((last_close / prev_close - 1) * 100, 2)
        return {
            "code": t["code"],
            "market": t["market"],
            "key": f"{t['market']}{t['code']}",
            "name": t["name"],
            "price": t["price"] if t["price"] is not None else round(last_close, 4),
            "change_pct": chg,
            "amount": t["amount"],
            "as_of": krows[-1].date,
            "source": src,
            **hit,
        }

    hits: list[dict] = []
    failed = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_scan_one, t) for t in targets]
        for fut in as_completed(futs):
            try:
                res = fut.result()
                if res:
                    hits.append(res)
            except Exception:
                failed += 1

    hits.sort(key=lambda x: x.get("score", 0), reverse=True)
    return {
        "mode": mode,
        "scope": scope,
        "scanned": len(targets),
        "failed": failed,
        "matched": len(hits),
        "returned": min(len(hits), limit),
        "truncated": len(hits) > limit,
        "rows": hits[:limit],
    }


# ---------------------------------------------------------------- 4. 活跃榜 & 溢价机会

def active_funds(sort_by: str = "amount", limit: int = 80) -> dict:
    """场内基金活跃榜（东财 → 新浪跨厂商兜底）。"""
    try:
        j = _get_json(
            "https://push2.eastmoney.com/api/qt/clist/get",
            {
                "pn": "1", "pz": str(min(max(limit, 20), 200)), "po": "1", "np": "1",
                "fltt": "2", "invt": "2",
                "fid": {"amount": "f6", "change_pct": "f3", "turnover": "f8", "main_net": "f62"}.get(sort_by, "f6"),
                "fs": "b:MK0021,b:MK0022,b:MK0023,b:MK0024",
                "fields": "f2,f3,f5,f6,f8,f12,f14,f62",
            },
            "eastmoney",
        )
        diff = (j.get("data") or {}).get("diff") or []
        rows = []
        for x in diff:
            if not isinstance(x, dict):
                continue
            code = str(x.get("f12") or "")
            if len(code) != 6:
                continue
            mkt = _market_of_etf(code)
            rows.append({
                "code": code,
                "market": mkt,
                "key": f"{mkt}{code}",
                "name": str(x.get("f14") or code),
                "price": _num(x.get("f2")),
                "change_pct": _num(x.get("f3")),
                "amount": _num(x.get("f6")),
                "turnover_rate": _num(x.get("f8")),
                "main_net": _num(x.get("f62")),
            })
        return {
            "sort_by": sort_by,
            "total": (j.get("data") or {}).get("total") or len(rows),
            "returned": len(rows),
            "rows": rows[:limit],
            "source": "eastmoney",
        }
    except SourceError:
        blk = sources.funds_block(limit=limit)
        rows = []
        for r in blk.get("rows") or []:
            code = str(r.get("code") or "")
            if len(code) != 6:
                continue
            mkt = _market_of_etf(code)
            rows.append({
                "code": code,
                "market": mkt,
                "key": f"{mkt}{code}",
                "name": str(r.get("name") or code),
                "price": r.get("price"),
                "change_pct": r.get("change_pct"),
                "amount": r.get("amount"),
                "turnover_rate": None,
                "main_net": None,
            })
        key_fn = (
            (lambda x: x["change_pct"] if x["change_pct"] is not None else -999)
            if sort_by == "change_pct"
            else (lambda x: x["amount"] if x["amount"] is not None else -1)
        )
        rows.sort(key=key_fn, reverse=True)
        return {
            "sort_by": sort_by,
            "total": len(rows),
            "returned": len(rows[:limit]),
            "rows": rows[:limit],
            "source": blk.get("source") or "sina",
            "note": blk.get("note") or "东财榜单降级为新浪兜底（换手率与主力净流入暂缺）",
        }


def _fetch_prev_nav(code: str) -> float | None:
    """兜底取前日官方单位净值（天天基金 FundMNNBasicInformation）。"""
    try:
        r = requests.get(
            _QUOTA_API,
            params={
                "FCODE": code, "deviceid": "Wap", "plat": "Wap",
                "product": "EFund", "version": "2.0.0",
            },
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36"},
            timeout=6,
        )
        if r.status_code != 200:
            return None
        d = (r.json() or {}).get("Datas")
        if not isinstance(d, dict):
            return None
        return _num(d.get("DWJZ"))
    except Exception:
        return None


def premium_radar(limit: int = 60) -> dict:
    """场内基金溢价机会（东财 IOPV → 兜底前日官方净值）。"""
    try:
        j = _get_json(
            "https://push2.eastmoney.com/api/qt/clist/get",
            {
                "pn": "1", "pz": "150", "po": "1", "np": "1",
                "fltt": "2", "invt": "2", "fid": "f6",
                "fs": "b:MK0021,b:MK0022,b:MK0023,b:MK0024",
                "fields": "f2,f3,f6,f8,f12,f14,f18,f441",
            },
            "eastmoney",
        )
        diff = (j.get("data") or {}).get("diff") or []
        rows = []
        for x in diff:
            if not isinstance(x, dict):
                continue
            code = str(x.get("f12") or "")
            price = _num(x.get("f2"))
            iopv = _num(x.get("f441"))
            amt = _num(x.get("f6"))
            if len(code) != 6 or price is None or price <= 0:
                continue
            if amt is not None and amt < 1e6:
                continue
            if iopv is None or iopv <= 0:
                continue
            mkt = _market_of_etf(code)
            rows.append({
                "code": code,
                "market": mkt,
                "key": f"{mkt}{code}",
                "name": str(x.get("f14") or code),
                "price": price,
                "iopv": iopv,
                "premium_pct": round((price / iopv - 1) * 100, 2),
                "change_pct": _num(x.get("f3")),
                "amount": amt,
                "turnover_rate": _num(x.get("f8")),
                "basis": "IOPV 盘中参考净值",
            })
        rows.sort(key=lambda r: r["premium_pct"] if r["premium_pct"] is not None else -999, reverse=True)
        return {
            "returned": min(len(rows), limit),
            "total_eligible": len(rows),
            "rows": rows[:limit],
            "source": "eastmoney",
            "note": "按盘中参考净值（IOPV）计算溢价率，已过滤成交额 < 100 万标的；QDII 跨时区标的需结合隔夜海外涨跌与基金页重仓测算复核。",
        }
    except SourceError:
        blk = sources.funds_block(limit=min(limit, 36))
        candidates = [
            r for r in (blk.get("rows") or [])
            if len(str(r.get("code") or "")) == 6 and r.get("price") and r["price"] > 0
        ]
        rows = []

        def _work(r: dict) -> dict | None:
            code = str(r["code"])
            nav = _fetch_prev_nav(code)
            if nav is None or nav <= 0:
                return None
            mkt = _market_of_etf(code)
            return {
                "code": code,
                "market": mkt,
                "key": f"{mkt}{code}",
                "name": str(r.get("name") or code),
                "price": r["price"],
                "iopv": nav,
                "premium_pct": round((r["price"] / nav - 1) * 100, 2),
                "change_pct": r.get("change_pct"),
                "amount": r.get("amount"),
                "turnover_rate": None,
                "basis": "前日官方净值（降级）",
            }

        with ThreadPoolExecutor(max_workers=8) as ex:
            for item in ex.map(_work, candidates):
                if item:
                    rows.append(item)
        rows.sort(key=lambda r: r["premium_pct"] if r["premium_pct"] is not None else -999, reverse=True)
        return {
            "returned": min(len(rows), limit),
            "total_eligible": len(rows),
            "rows": rows[:limit],
            "source": f"{blk.get('source') or 'sina'}+fundmobapi",
            "note": "东财盘中 IOPV 暂不可用，已自动降级为「场内现价 ÷ 前日官方净值」计算溢价率（存在 T-1 滞后，请结合盘中重仓测算复核）。",
        }


# ---------------------------------------------------------------- 5. 额度宝（全量 QDII 申购限额监控）

_QUOTA_API = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNNBasicInformation"
_QDII_RANK_API = (
    "https://fund.eastmoney.com/data/rankhandler.aspx"
    "?op=ph&dt=kf&ft=qdii&rs=&gs=0&sc=1nzf&st=desc&qdii=&tabSubtype=,,,,,&pi=1&pn=120&dx=1"
)


def _classify_region(name: str) -> str:
    if any(k in name for k in ("纳斯达克", "纳指", "标普", "美国", "道琼斯", "美股", "费城")):
        return "美国"
    if any(k in name for k in ("港", "恒生", "中概", "亚太", "日经", "日本", "印度", "越南", "东南亚", "亚洲")):
        return "亚太"
    if any(k in name for k in ("德国", "法国", "欧洲", "英国")):
        return "欧洲"
    if any(k in name for k in ("黄金", "原油", "油气", "商品", "资源")):
        return "商品"
    return "其他"


def _normalize_quota_status(sgzt: str) -> str:
    s = (sgzt or "").strip()
    if not s:
        return "unknown"
    if any(k in s for k in ("暂停", "封闭", "停止")):
        return "suspended"
    if "限" in s:
        return "limited"
    if any(k in s for k in ("开放", "正常")):
        return "open"
    return "unknown"


def _fetch_qdii_universe(limit: int = 80) -> list[dict]:
    """从天天基金排行获取热门 QDII 列表（含近1年收益）。"""
    r = requests.get(
        _QDII_RANK_API,
        headers={"User-Agent": sources.UA, "Referer": "https://fund.eastmoney.com/data/fundranking.html"},
        timeout=12,
    )
    if r.status_code != 200:
        raise SourceError(f"QDII 列表 HTTP {r.status_code}")
    m = re.search(r"datas:\s*\[(.*?)\]", r.text, re.S)
    if not m:
        raise SourceError("QDII 列表格式异常")
    items = re.findall(r'"([^"]+)"', m.group(1))
    out = []
    for raw in items[:limit]:
        cols = raw.split(",")
        if len(cols) < 12:
            continue
        code, name = cols[0].strip(), cols[1].strip()
        ret_1y = _num(cols[11]) if len(cols) > 11 else None
        if len(code) == 6:
            out.append({
                "code": code,
                "name": name,
                "region": _classify_region(name),
                "return_1y": ret_1y,
            })
    return out


def _fetch_single_quota(code: str) -> dict | None:
    try:
        r = requests.get(
            _QUOTA_API,
            params={
                "FCODE": code, "deviceid": "Wap", "plat": "Wap",
                "product": "EFund", "version": "2.0.0",
            },
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36"},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        d = (r.json() or {}).get("Datas")
        if not isinstance(d, dict):
            return None
        sgzt = str(d.get("SGZT") or "").strip()
        st = _normalize_quota_status(sgzt)
        # 铁律：暂停申购时源返回的 MAXSG 无效，必须置 None
        raw_max = _num(d.get("MAXSG"))
        max_amt = None if st == "suspended" else raw_max
        return {
            "status": st,
            "status_text": sgzt,
            "max_amount": max_amt,
            "name": str(d.get("SHORTNAME") or ""),
        }
    except Exception:
        return None


def detect_quota_changes(today_rows: list[dict], prev_map: dict[str, dict]) -> list[dict]:
    """比对当日快照与前一日快照，检出三类利好异动：放开 / 增额 / 取消限额。"""
    changes: list[dict] = []
    for row in today_rows:
        code = row["code"]
        prev = prev_map.get(code)
        if not prev:
            continue
        old_st, new_st = prev.get("status"), row.get("status")
        old_m, new_m = prev.get("max_amount"), row.get("max_amount")
        kind = None
        detail = None
        if old_st == "suspended" and new_st in ("limited", "open"):
            kind = "reopened"
            detail = "暂停 → 恢复申购" + (f"（限 {new_m:.0f} 元）" if new_st == "limited" and new_m else "（不限额）")
        elif old_st == "limited" and new_st == "open":
            kind = "unlimited"
            detail = f"限 {old_m:.0f} 元 → 取消限额" if old_m else "限大额 → 取消限额"
        elif old_st == "limited" and new_st == "limited" and old_m and new_m and new_m > old_m:
            kind = "increased"
            detail = f"单日限额上调：{old_m:.0f} → {new_m:.0f} 元"
        if kind:
            changes.append({
                "code": code,
                "name": row["name"],
                "region": row["region"],
                "kind": kind,
                "detail": detail,
            })
    return changes


def quota_bao(
    conn,
    region: str | None = None,
    status: str | None = None,
    sort_by: str = "quota_asc",
    refresh: bool = False,
    limit: int = 80,
) -> dict:
    """额度宝主入口：按日缓存到 DuckDB `quota_snapshots`，自动比对前一日快照异动。"""
    today = datetime.now(BJ).strftime("%Y-%m-%d")

    cached = conn.execute(
        "SELECT code, name, region, status, status_text, max_amount, return_1y, fetched_at "
        "FROM quota_snapshots WHERE snap_date = ?",
        [today],
    ).fetchall()

    rows: list[dict] = []
    if cached and not refresh:
        for r in cached:
            rows.append({
                "code": r[0], "name": r[1], "region": r[2],
                "status": r[3], "status_text": r[4],
                "max_amount": r[5], "return_1y": r[6], "fetched_at": r[7],
            })
    else:
        universe = _fetch_qdii_universe(limit=limit)
        now_s = datetime.now(BJ).isoformat(timespec="seconds")

        def _work(u: dict) -> dict:
            q = _fetch_single_quota(u["code"])
            return {
                "code": u["code"],
                "name": (q.get("name") if q and q.get("name") else u["name"]),
                "region": u["region"],
                "status": q["status"] if q else "unknown",
                "status_text": q["status_text"] if q else "未获取到",
                "max_amount": q["max_amount"] if q else None,
                "return_1y": u["return_1y"],
                "fetched_at": now_s,
            }

        with ThreadPoolExecutor(max_workers=10) as ex:
            for res in ex.map(_work, universe):
                rows.append(res)

        if rows:
            conn.execute("DELETE FROM quota_snapshots WHERE snap_date = ?", [today])
            for r in rows:
                conn.execute(
                    "INSERT OR REPLACE INTO quota_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
                    [today, r["code"], r["name"], r["region"], r["status"],
                     r["status_text"], r["max_amount"], r["return_1y"], r["fetched_at"]],
                )

    # 读取最近一次历史快照以检测变动
    prev_date_row = conn.execute(
        "SELECT MAX(snap_date) FROM quota_snapshots WHERE snap_date < ?", [today]
    ).fetchone()
    prev_date = prev_date_row[0] if prev_date_row else None
    prev_map: dict[str, dict] = {}
    if prev_date:
        for r in conn.execute(
            "SELECT code, status, max_amount FROM quota_snapshots WHERE snap_date = ?",
            [prev_date],
        ).fetchall():
            prev_map[r[0]] = {"status": r[1], "max_amount": r[2]}

    changes = detect_quota_changes(rows, prev_map)

    # 筛选
    filtered = rows
    if region and region != "全部":
        filtered = [r for r in filtered if r["region"] == region]
    if status and status != "all":
        filtered = [r for r in filtered if r["status"] == status]

    # 排序（默认额度从小到大：限得越死越紧缺，暂停排后、不限额排最后）
    def _sort_key(r: dict):
        if sort_by == "return_desc":
            return (0 if r["return_1y"] is not None else 1, -(r["return_1y"] or -9999))
        if sort_by == "quota_desc":
            return (0 if r["max_amount"] is not None else 1, -(r["max_amount"] or 0))
        # quota_asc (default): limited asc -> suspended -> open -> unknown
        if r["status"] == "limited":
            return (0, r["max_amount"] if r["max_amount"] is not None else 1e18)
        if r["status"] == "suspended":
            return (1, 0)
        if r["status"] == "open":
            return (2, 0)
        return (3, 0)

    filtered.sort(key=_sort_key)
    counts = {
        "total": len(rows),
        "limited": sum(1 for r in rows if r["status"] == "limited"),
        "suspended": sum(1 for r in rows if r["status"] == "suspended"),
        "open": sum(1 for r in rows if r["status"] == "open"),
    }
    return {
        "snap_date": today,
        "prev_date": prev_date,
        "counts": counts,
        "changes": changes,
        "returned": len(filtered),
        "rows": filtered,
        "note": (
            "单日申购上限来自天天基金 FundMNNBasicInformation（按日落库缓存）；"
            "暂停申购时源返回金额无效，不展示。异动提醒通过比对本地最近一次历史快照生成。"
        ),
    }
