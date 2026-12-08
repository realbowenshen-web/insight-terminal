"""洞见终端 · 本机服务（FastAPI）。

分层：市场总览 / 个股详情 / 选股 / 回测 / 择时 / 自选 / 诊断。

铁律（与 sources / indicators / backtest 保持一致）：
- 取不到就是 null，绝不回空数组冒充"没有"；
- 分块失败必须同时返回 <块>_error，前端据此显示"这块坏了"而不是"这块是空"；
- 同屏并列的数字走同一份快照（sources 内 45s 缓存 + breadth_from_rows 纯函数）；
- 截断可见（total / returned / truncated），不静默只给尾巴。
"""
from __future__ import annotations

import json
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import flow
from . import fund_radar
from . import fundamentals
from . import funds
from . import indicators as ind
from . import journal
from . import margin, quality
from . import options as opt
from . import ticks
from . import portfolio, regime, valuation
from . import sources, timing, value300, resilience
from .backtest import BacktestConfig, Bar, Backtester, CostModel, RiskConfig
from .db import connect, db_path, migrate
from .scanner import Filter
from .scanner import scan as run_scan
from .sources import (FS_ALL_A, KIND_ETF, KIND_FUND_OTC, KIND_INDEX,
                      KIND_LOF, KIND_STOCK, SourceError,
                      fetch_kline_daily, fqt_of, parse_symbol)
from .strategies import STRATEGIES, build, last_signals
from .strategies import events as strategy_events_fn

#: 标的类别 → 界面标签。**只此一份**：先前 4 个端点各抄了一个字典，
#: 加"指数"时漏了两处，搜索结果里直接显示成 `stock` 这种机器话。
_TYPE_LABEL = {KIND_STOCK: "股票", KIND_ETF: "场内ETF", KIND_LOF: "场内LOF",
               KIND_INDEX: "指数", KIND_FUND_OTC: "场外基金"}


def _type_label(kind: str | None) -> str:
    return _TYPE_LABEL.get(kind or "", kind or "未知")


VERSION = "0.14.0"
BJ = timezone(timedelta(hours=8))

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    conn = connect()
    try:
        done = migrate(conn)
        if done:
            print(f"[migrate] applied: {done}")
    finally:
        conn.close()
    import threading
    threading.Thread(target=value300.warm_cache_loop, daemon=True, name="v300-warm").start()
    yield


app = FastAPI(title="InsightTerminal", version=VERSION, lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


def _now_bj() -> str:
    return datetime.now(BJ).isoformat(timespec="seconds")


def _sym(symbol: str) -> tuple[str, str]:
    try:
        return parse_symbol(symbol)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


_INSERT_KLINE = (
    # 12 列：symbol, market, date, open, close, high, low, volume, amount,
    #         source, fqt, fetched_at —— 加列必须同步这里（0003 加入了 market）
    "INSERT OR REPLACE INTO kline_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
)


def _kline_series(code: str, market: str, refresh: bool = False,
                  want: int = 600) -> dict:
    """日K序列（date 升序）。库里当日已取过就读库，否则走 东财->腾讯->新浪 回退链入库。

    返回 total=库里该标的全部根数；调用方自己决定展示多少（截断要对用户可见）。

    **缓存键必须带 market**（血证 2026-12-06）：`symbol` 只有 6 位代码，
    上证指数 000001 与平安银行 000001 在同一个键上，谁后写谁覆盖 ——
    用户打开平安银行会读到上证指数的价格。所以读写一律
    `WHERE symbol=? AND market=?`，主键见 migrations/0003。

    **fqt 必须跟着源走**：东财/腾讯取的是前复权（fqt=1 / qfq），新浪日K
    接口没有复权参数、是未复权价。把新浪的未复权价写进 fqt='qfq' 就是在
    撒谎，会让回测把两套口径混算。所以换源重取时先清掉该标的旧行，
    保证一条序列只有一种口径，并把 fqt 回传给调用方去标注。
    """
    conn = connect()
    try:
        fresh = conn.execute(
            "SELECT count(*) FROM kline_daily WHERE symbol=? AND market=? "
            "AND fetched_at >= ?",
            [code, market, _now_bj()[:10]],
        ).fetchone()[0]
        source = None
        fetched = None
        fqt = None
        if refresh or not fresh:
            rows, source = fetch_kline_daily(code, market, limit=want)
            fqt = fqt_of(source)
            now = _now_bj()
            conn.execute(
                "DELETE FROM kline_daily WHERE symbol=? AND market=?",
                [code, market],
            )
            for r in rows:
                conn.execute(_INSERT_KLINE, [
                    code, market, r.date, r.open, r.close, r.high, r.low,
                    r.volume, r.amount, source, fqt, now,
                ])
            fetched = len(rows)
        recs = conn.execute(
            "SELECT date, open, close, high, low, volume, amount, source, fqt "
            "FROM kline_daily WHERE symbol=? AND market=? ORDER BY date",
            [code, market],
        ).fetchall()
    finally:
        conn.close()
    return {
        "rows": recs,
        "source": source or (recs[-1][7] if recs else None),
        "fqt": fqt or (recs[-1][8] if recs else None),
        "fetched": fetched,
        "total": len(recs),
    }


def _bar_json(r) -> dict:
    return {"date": r[0], "open": r[1], "close": r[2], "high": r[3],
            "low": r[4], "volume": r[5], "amount": r[6]}


def _round_seq(seq, nd: int = 3) -> list:
    return [None if v is None else round(v, nd) for v in seq]


# ============================ 健康 / 诊断 ============================

@app.get("/health")
def health():
    return {"ok": True, "version": VERSION, "db": str(db_path())}


@app.get("/api/diagnostics")
def diagnostics():
    """逐项自检数据源。任何一项失败都如实带错误，不吞。"""

    def _kline_check() -> dict:
        rows, src = fetch_kline_daily("600519", "sh", 30)
        return {"根数": len(rows), "源": src}

    def _snapshot_check() -> dict:
        """快照自检必须交代"这次是真拉还是吃了缓存"。

        fetch_all_a_shares 有 45 秒 TTL，命中缓存时耗时只有 0ms；
        若不写明"缓存 X 秒前"，用户看到 0ms 会以为这一项根本没执行。
        """
        rows = sources.fetch_all_a_shares()
        inf = sources.snapshot_info()
        return {"只数": len(rows), "源": inf["source"], "完整": inf["complete"],
                "快照年龄秒": inf["age_seconds"]}

    def _sectors_check(kind: str) -> dict:
        blk = sources.sectors_block(kind, 20)
        return {"条数": len(blk["rows"]), "源": blk["source"]}

    def _funds_check() -> dict:
        blk = sources.funds_block(20)
        return {"只数": len(blk["rows"]), "源": blk["source"]}

    def _minute_check() -> dict:
        """分时自检要报"用的是哪家" —— 兜底生效时用户得知道看到的是谁的数据。"""
        rows, src = sources.fetch_minute("600519", "sh")
        return {"点": len(rows), "源": src}

    def _finance_check() -> dict:
        """财报自检报报告期与口径 —— 「哪一期」比「有没有数」更重要。"""
        fin = fundamentals.fetch_indicators("600519", "sh", 1)
        p = fin["latest"] or {}
        return {"期": p.get("period"), "营收同比%": p.get("revenue_yoy_pct"),
                "ROE%": p.get("roe_pct"), "源": fin["source"],
                "降级": fin["degraded"]}

    def _margin_check() -> dict:
        """两融自检报「标的类型」与「取到几天」—— 非标的返回空集是正常的，
        自检不能把正常当失败，也不能把失败当正常。"""
        m = margin.stock_margin("600519", "sh", 20)
        return {"适用": m["applicable"], "天数": m["returned"],
                "最新": (m["latest"] or {}).get("date"),
                "占比%": (m["latest"] or {}).get("fin_balance_pct_cap")}

    def _forecast_check() -> dict:
        f = fundamentals.performance_forecast("600519", "sh", 4)
        return {"预告": len(f["forecasts"]), "快报": len(f["expresses"]),
                "单边失败": f["errors"] or None}

    def _fund_industry_check() -> dict:
        ind = funds.industry_allocation("110022", 1)
        latest = ind.get("latest") or {}
        return {"适用": ind["applicable"], "期": latest.get("period"),
                "行业数": len(latest.get("items") or [])}

    def _fund_fee_check() -> dict:
        fee = funds.fee_ladder("110022")
        return {"适用": fee["applicable"], "申购档": len(fee["purchase"]),
                "赎回档": len(fee["redeem"])}

    def _ticks_check() -> dict:
        """逐笔自检：源方只留当日，非交易时段返回空是正常的，不能判故障。"""
        try:
            t = ticks.stock_ticks("600519", "sh", 50)
            return {"笔数": t["returned"],
                    "主买占比": (t["stats"] or {}).get("buy_ratio"),
                    "窗口": (t["stats"] or {}).get("window"), "源": t["source"]}
        except SourceError as e:
            if "没有返回任何逐笔" in str(e):
                return {"笔数": 0, "说明": "非交易时段或停牌，源方无当日逐笔"}
            raise

    def _options_check() -> dict:
        o = opt.option_chain("510050")
        st = o["stats"]
        return {"合约": st["contracts"], "PCR(持仓)": st["pcr_oi"],
                "近月": st["max_pain_month"], "标的价": o["spot"], "源": o["source"]}

    checks: list[tuple[str, Any]] = [
        ("日K · 600519", _kline_check),
        ("全市场快照", _snapshot_check),
        ("指数", lambda: {"个": len(sources.fetch_indices()[0])}),
        ("行业板块", lambda: _sectors_check("industry")),
        ("概念板块", lambda: _sectors_check("concept")),
        ("场内基金", _funds_check),
        ("分时 · 600519", _minute_check),
        ("财报 · 600519", _finance_check),
        ("实时报价 · 600519", lambda: {"价": sources.fetch_quote("600519", "sh")["price"]}),
        ("两融 · 600519", _margin_check),
        ("业绩预告 · 600519", _forecast_check),
        ("行业配置 · 110022", _fund_industry_check),
        ("费率阶梯 · 110022", _fund_fee_check),
        ("逐笔成交 · 600519", _ticks_check),
        ("ETF期权 · 510050", _options_check),
    ]
    out = []
    for name, fn in checks:
        t0 = time.time()
        try:
            detail = fn()
            out.append({"name": name, "ok": True, "ms": round((time.time() - t0) * 1000),
                        "detail": detail, "error": None})
        except Exception as e:  # noqa: BLE001 —— 自检页就是用来如实报错的
            out.append({"name": name, "ok": False, "ms": round((time.time() - t0) * 1000),
                        "detail": None, "error": f"{type(e).__name__}: {e}"})
    return {"version": VERSION, "db": str(db_path()), "as_of": _now_bj(),
            "all_ok": all(c["ok"] for c in out), "checks": out}


# ============================ 市场 ============================

@app.get("/api/market/overview")
def market_overview():
    """市场总览：并发拉取指数 + 全市场快照 + 板块 + 基金 + 贪婪温度，缩短首屏冷启动延迟。"""
    from concurrent.futures import ThreadPoolExecutor
    out: dict[str, Any] = {"as_of": _now_bj()}

    ex = ThreadPoolExecutor(max_workers=6)
    try:
        f_idx = ex.submit(sources.fetch_indices)
        f_all = ex.submit(sources.fetch_all_a_shares)
        f_sec_i = ex.submit(sources.sectors_block, "industry", 12)
        f_sec_c = ex.submit(sources.sectors_block, "concept", 12)
        f_funds = ex.submit(sources.funds_block, 12)
        f_val = ex.submit(valuation.index_valuation_list, 200)
        f_k = ex.submit(fetch_kline_daily, "000300", "sh", 260)

        try:
            out["indices"], out["indices_source"] = f_idx.result()
            out["indices_error"] = None
        except SourceError as e:
            out["indices"], out["indices_source"] = None, None
            out["indices_error"] = str(e)

        rows: list[dict] = []
        snap_err: str | None = None
        try:
            rows = f_all.result()
        except SourceError as e:
            snap_err = str(e)

        if rows:
            try:
                out["breadth"] = timing.breadth_from_rows(rows)
                out["breadth_error"] = None
            except RuntimeError as e:
                out["breadth"], out["breadth_error"] = None, str(e)
            valid = [r for r in rows if r.get("change_pct") is not None and r.get("price")]
            out["gainers"] = sorted(valid, key=lambda r: r["change_pct"], reverse=True)[:12]
            out["losers"] = sorted(valid, key=lambda r: r["change_pct"])[:12]
            out["universe"] = {"total": len(rows), "with_change": len(valid)}
        else:
            out["breadth"], out["breadth_error"] = None, snap_err or "全市场快照为空"
            out["gainers"] = out["losers"] = out["universe"] = None

        for key, fut in (("sectors_industry", f_sec_i), ("sectors_concept", f_sec_c), ("funds", f_funds)):
            try:
                blk = fut.result()
                if key.startswith("sectors_") and isinstance(blk, dict) and isinstance(blk.get("rows"), list):
                    for sr in blk["rows"]:
                        if isinstance(sr, dict) and sr.get("name"):
                            sr["etfs"] = fund_radar.sector_etfs_for(sr["name"])
                out[key] = blk
                out[f"{key}_error"] = None
            except SourceError as e:
                out[key], out[f"{key}_error"] = None, str(e)

        val_summary = None
        hs300_closes = None
        try:
            vi = f_val.result(timeout=1.5)
            if isinstance(vi, dict):
                val_summary = vi.get("summary") or {"grades": vi.get("grades")}
        except Exception:
            pass
        try:
            kr, _ = f_k.result(timeout=1.5)
            hs300_closes = [k.close for k in kr if k.close is not None]
        except Exception:
            pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    out["greed"] = timing.greed_temperature(out.get("breadth"), val_summary, hs300_closes)
    out["calendar"] = timing.trading_calendar_status()

    info = sources.snapshot_info()
    out["snapshot"] = info
    if rows and not info["complete"]:
        out["warning"] = (f"全市场快照不完整：源报 {info['total']} 只，"
                          f"实取 {info['fetched']} 只（缺 {info['missing']} 只），"
                          "情绪与榜单可能有偏差")
    return out


@app.get("/api/indices")
def indices():
    try:
        rows, source = sources.fetch_indices()
        return {"rows": rows, "source": source, "error": None}
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/market/list")
def market_list(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort: str = "f3",
    asc: bool = False,
    fs: str = FS_ALL_A,
):
    try:
        return sources.fetch_market_list(page, page_size, fs, sort, asc)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(20, ge=1, le=50)):
    """统一搜索：A 股 + 场内 ETF/LOF + 场外基金，一个框搜全平台。

    为什么要重写（2026-12-06）：原来只搜 A 股快照，用户搜"创新药"、"消费"
    一条基金都出不来 —— 而"选基"正是这个平台的主线之一。基金名也不在
    A 股快照里，靠快照永远搜不到。

    三段取数：
      1. **精确代码**：`of000001` 直查场外基金；6 位纯代码直查报价（股票/ETF/LOF 通吃）
      2. **A 股快照**：代码或名称包含匹配
      3. **基金名录**（3 万只，磁盘缓存一天）：代码/名称/拼音缩写匹配

    `exact` 回的是**统一 key**（`sh600519` / `of000001`），前端拿它直接跳详情，
    不需要自己拼前缀。
    """
    t = q.strip().lower()
    if not t:
        return {"query": q, "total": 0, "rows": [], "exact": None,
                "stocks": [], "funds": []}

    exact = None
    # ---- 1) 精确代码 ----
    if re.fullmatch(r"(of|sh|sz|bj)\d{6}", t):
        try:
            inst = sources.parse_instrument(t)
            if inst.kind == KIND_FUND_OTC:
                d = funds.otc_detail(inst.code)
                exact = {"key": inst.key, "code": inst.code, "market": inst.market,
                         "kind": inst.kind, "name": d.get("name"),
                         "type_label": "场外基金", "price": d["nav"]["latest"],
                         "change_pct": (d["nav"]["points"][-1].get("ret")
                                        if d["nav"]["points"] else None),
                         "price_label": "净值"}
            else:
                qt = sources.fetch_quote(inst.code, inst.market)
                exact = {"key": inst.key, "code": inst.code, "market": inst.market,
                         "kind": inst.kind, "name": qt.get("name"),
                         "type_label": _type_label(inst.kind),
                         "price": qt.get("price"),
                         "change_pct": qt.get("change_pct"),
                         "change": qt.get("change"), "amount": qt.get("amount"),
                         "turnover": qt.get("turnover"), "pe": qt.get("pe"),
                         "market_cap": qt.get("market_cap"),
                         "industry": qt.get("industry"), "price_label": "最新价"}
        except (ValueError, SourceError):
            exact = None      # 代码不存在就退回名称搜索，不报错
    elif re.fullmatch(r"\d{6}", t):
        # 纯 6 位：先按场内查（覆盖股票/ETF/LOF），查不到再试场外基金
        try:
            inst = sources.parse_instrument(t)
            qt = sources.fetch_quote(inst.code, inst.market)
            if qt.get("name"):
                exact = {"key": inst.key, "code": inst.code, "market": inst.market,
                         "kind": inst.kind, "name": qt.get("name"),
                         "type_label": _type_label(inst.kind),
                         "price": qt.get("price"),
                         "change_pct": qt.get("change_pct"),
                         "change": qt.get("change"), "amount": qt.get("amount"),
                         "turnover": qt.get("turnover"), "pe": qt.get("pe"),
                         "market_cap": qt.get("market_cap"),
                         "industry": qt.get("industry"), "price_label": "最新价"}
        except (ValueError, SourceError):
            exact = None
        if exact is None:
            hits = [h for h in funds.search_funds(t, 3) if h["code"] == t]
            if hits:
                h = hits[0]
                try:
                    d = funds.fund_detail(h["key"])
                    exact = {"key": h["key"], "code": h["code"], "market": h["market"],
                             "kind": h["kind"], "name": d.get("name") or h["name"],
                             "type_label": h["type"], "price": d["nav"]["latest"],
                             "change_pct": (d["nav"]["points"][-1].get("ret")
                                            if d["nav"]["points"] else None),
                             "price_label": "净值"}
                except (SourceError, ValueError):
                    exact = {**h, "type_label": h["type"], "price": None,
                             "change_pct": None, "price_label": "净值"}

    # ---- 2) A 股快照 ----
    raw = t[2:] if t[:2] in ("sh", "sz", "bj") else t
    stocks = []
    try:
        rows = sources.fetch_all_a_shares()
    except SourceError:
        rows = []
    for r in rows:
        if raw in str(r.get("code") or "") or raw in str(r.get("name") or "").lower():
            stocks.append({
                # 兜底也不能写死 sh —— 那正是"平安银行变成上证指数"的成因。
                # 快照行现在自带 market，万一缺了就用同一套代码段规则现推。
                "key": f"{r.get('market') or sources.market_of_code(str(r.get('code') or ''))}{r.get('code')}",
                "code": r.get("code"),
                "market": r.get("market") or sources.market_of_code(str(r.get("code") or "")),
                "kind": KIND_STOCK, "name": r.get("name"),
                "type_label": "股票", "price": r.get("price"),
                "change_pct": r.get("change_pct"), "amount": r.get("amount"),
                "turnover": r.get("turnover"), "pe": r.get("pe"),
                "market_cap": r.get("market_cap"),
                "industry": r.get("industry"), "price_label": "最新价",
            })
    stocks.sort(key=lambda r: (
        0 if str(r["code"]).startswith(raw) else 1,
        0 if str(r["name"] or "").lower().startswith(raw) else 1,
        str(r["code"])))
    if exact and exact.get("key"):
        stocks = [r for r in stocks if r["key"] != exact["key"]]

    # ---- 3) 基金名录 ----
    fund_hits: list[dict] = []
    try:
        for h in funds.search_funds(t, limit):
            fund_hits.append({
                "key": h["key"], "code": h["code"], "market": h["market"],
                "kind": h["kind"], "name": h["name"], "type_label": h["type"],
                "price": None, "change_pct": None, "price_label": "净值",
            })
    except SourceError:
        pass
    if exact and exact.get("key"):
        fund_hits = [r for r in fund_hits if r["key"] != exact["key"]]

    merged = ([{**exact, "exact": True}] if exact else []) + stocks + fund_hits
    return {
        "query": q, "total": len(merged), "rows": merged[:limit],
        "exact": exact.get("key") if exact else None,
        "stocks": stocks[:limit], "funds": fund_hits[:limit],
        "snapshot": sources.snapshot_info(),
    }


@app.get("/api/sectors")
def sectors(kind: str = Query("industry", pattern="^(industry|concept)$"),
            limit: int = Query(20, ge=1, le=200)):
    try:
        blk = sources.sectors_block(kind, limit)
        return {"kind": kind, "rows": blk["rows"], "source": blk["source"],
                "note": blk["note"], "error": None}
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/funds")
def funds_list(limit: int = Query(20, ge=1, le=200)):
    # 函数名不能叫 `funds` —— 那会把模块 `funds` 在 main 的命名空间里遮住，
    # 于是 `funds.search_funds()` 变成 `'function' object has no attribute`（血证）。
    try:
        blk = sources.funds_block(limit)
        return {"rows": blk["rows"], "source": blk["source"],
                "note": blk["note"], "error": None}
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


# ============================ 日K / 个股 ============================

@app.get("/api/kline/daily")
def get_kline_daily(
    symbol: str = Query(..., description="600519 / sh600519"),
    limit: int = Query(250, ge=1, le=1000),
    refresh: bool = False,
):
    code, market = _sym(symbol)
    try:
        s = _kline_series(code, market, refresh, want=max(500, limit))
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    recs = s["rows"][-limit:]
    return {
        "symbol": code, "market": market,
        "total": s["total"], "returned": len(recs),
        "truncated": s["total"] > len(recs), "source": s["source"],
        "fqt": s["fqt"],
        "fetched": s["fetched"], "rows": [_bar_json(r) for r in recs],
    }


def _bars_from_rows(rows) -> list[Bar]:
    """库里/源里的行 -> Bar 序列。

    开盘/最高/最低缺失时拿**收盘价**顶替，绝不用 0：
    一根 high=0 的 K 线会让 HHV(H,N) 变成 0，RSV 分母连同分子一起塌成 0，
    KD/动能全线失真，而且不会报错 —— 用户只会觉得"策略怎么一直不出信号"。
    收盘价是同一根 K 线里唯一确定已知的价格，用它顶多损失一天振幅，
    用 0 会把整段历史都污染掉。
    """
    out: list[Bar] = []
    for r in rows:
        close = r[2]
        if close is None:
            continue
        out.append(Bar(
            date=r[0], open=r[1] if r[1] is not None else close, close=close,
            high=r[3] if r[3] is not None else close,
            low=r[4] if r[4] is not None else close,
            volume=r[5],
        ))
    return out


@app.get("/api/stock/{symbol}")
def get_stock(symbol: str, limit: int = Query(250, ge=30, le=1000),
              refresh: bool = False):
    """个股详情：报价 + 日K + 全套指标 + 8 个策略当前信号。

    指标在**完整历史**上算完再截取尾部 —— 先截断再算会让 MA250 整条为 null。
    """
    code, market = _sym(symbol)

    quote = None
    quote_error = None
    try:
        quote = sources.fetch_quote(code, market)
    except SourceError as e:
        quote_error = str(e)

    try:
        s = _kline_series(code, market, refresh, want=max(600, limit))
    except SourceError as e:
        raise HTTPException(502, f"日K取不到：{e}") from None

    rows = s["rows"]
    if not rows:
        raise HTTPException(502, "库里没有该标的日K，且数据源未返回任何行")

    bars = _bars_from_rows(rows)
    if len(bars) < 60:
        raise HTTPException(
            502, f"历史数据不足：有效 {len(bars)} 根，至少 60 根才能给出指标与信号"
        )

    close = [b.close for b in bars]
    high = [b.high for b in bars]
    low = [b.low for b in bars]
    vol = [b.volume for b in bars]
    allind = ind.compute_all(close, high, low, vol)

    take = min(limit, len(bars))
    return {
        "symbol": code, "market": market,
        "name": (quote or {}).get("name"),
        "quote": quote, "quote_error": quote_error,
        "kline": {
            "total": len(bars), "returned": take, "truncated": len(bars) > take,
            "source": s["source"], "fqt": s["fqt"], "fetched": s["fetched"],
            "dropped_missing_close": len(rows) - len(bars),
            "rows": [{"date": b.date, "open": b.open, "close": b.close,
                      "high": b.high, "low": b.low, "volume": b.volume}
                     for b in bars[-take:]],
        },
        "indicators": {k: _round_seq(v[-take:]) for k, v in allind.items()},
        "indicators_last": {k: (None if (x := ind.last_valid(v)) is None
                                else round(x, 4))
                            for k, v in allind.items()},
        "signals": last_signals(bars),
        "as_of": _now_bj(),
    }


@app.get("/api/minute/{symbol}")
def get_minute(symbol: str):
    code, market = _sym(symbol)
    try:
        points, source = sources.fetch_minute(code, market)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {
        "symbol": code, "market": market, "points": points, "source": source,
        # 分时数据属于哪一天：源里没给就是 None，界面显示"—"而不是拿今天硬填
        "date": next((p["date"] for p in points if p.get("date")), None),
    }


@app.get("/api/stock/{symbol}/financials")
def get_financials(symbol: str, periods: int = Query(9, ge=1, le=20)):
    """财务主要指标（按报告期，新→旧）。

    指数/场内基金/场外基金没有财报口径：这类请求返回 `applicable=false` 与原因，
    **不返回空数组** —— 空数组会被前端读成「这家公司连一季报都没出」，
    而真实含义是「财报这个东西对它不存在」。
    """
    code, market = _sym(symbol)
    ok, why = fundamentals.applicable(code, market)
    if not ok:
        return {"symbol": code, "market": market, "applicable": False,
                "reason": why, "periods": [], "latest": None,
                "source": None, "degraded": False, "notes": [],
                "as_of": _now_bj()}
    try:
        fin = fundamentals.fetch_indicators(code, market, periods)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"symbol": code, "market": market, "applicable": True, "reason": None,
            **fin, "as_of": _now_bj()}


@app.get("/api/stock/{symbol}/forecast")
def get_forecast(symbol: str):
    """业绩预告 + 业绩快报。两块各自容错，`errors` 里如实列出哪块没取到。"""
    code, market = _sym(symbol)
    try:
        out = fundamentals.performance_forecast(code, market)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"symbol": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/stock/{symbol}/margin")
def get_margin(symbol: str, days: int = Query(20, ge=5, le=60)):
    """个股两融。非两融标的返回 `applicable=false`，不是 502。

    这两件事必须分开：不适用是「这只票没有这个市场」，502 是「源挂了」。
    混成一个错误码，用户在两融名单外的票上会一直点重试。
    """
    code, market = _sym(symbol)
    try:
        out = margin.stock_margin(code, market, days)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"symbol": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/stock/{symbol}/quality")
def get_quality(symbol: str):
    """财报异常信号。名字就是结论的边界：异常组合 ≠ 造假认定。"""
    code, market = _sym(symbol)
    try:
        out = quality.analyze(code, market)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"symbol": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/stock/{symbol}/ticks")
def get_ticks(symbol: str, limit: int = Query(400, ge=50, le=3000)):
    """当日逐笔成交。只有当日 —— 源方隔日清空，这里没有「历史逐笔」。"""
    code, market = _sym(symbol)
    try:
        out = ticks.stock_ticks(code, market, limit)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"symbol": code, "market": market, **out, "as_of": _now_bj()}


# ============================ 期权 ============================

@app.get("/api/options/underlyings")
def options_underlyings():
    """有 ETF 期权的标的清单（写死在代码里，因为这是交易所的产品清单，不是行情）。"""
    return {"rows": [{"code": k, "name": v} for k, v in opt.UNDERLYINGS.items()]}


@app.get("/api/options/chain")
def options_chain(underlying: str = Query(..., min_length=6, max_length=6)):
    """ETF 期权 T 型报价 + PCR + 最痛点位。"""
    try:
        out = opt.option_chain(underlying)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {**out, "as_of": _now_bj()}


# ============================ 选股 ============================

@app.get("/api/strategies")
def strategies():
    """策略库元信息（名称/说明/默认参数），供前端动态渲染参数表单。"""
    return {"rows": [
        {"key": k, "name": v["name"], "desc": v["desc"],
         "params": v.get("params") or {},
         # 出自哪套体系：内置的原公式与桌面端通用策略要能分得清
         "origin": v.get("origin")}
        for k, v in STRATEGIES.items()
    ]}


@app.get("/api/strategy/events")
def strategy_events(symbol: str, strategy: str, lookahead: int = 5,
                    limit: int = 20):
    """某个标的在某个策略下的历史触发点（含触发后 N 根的表现）。

    前端"策略信号"面板靠它给出"上次买点在哪天、之后涨没涨"，
    而不是只丢一个"当前空仓"给用户自己猜。
    """
    if strategy not in STRATEGIES:
        raise HTTPException(400, f"未知策略: {strategy}")
    if not 1 <= lookahead <= 60:
        raise HTTPException(400, "lookahead 必须在 1~60 之间")
    if not 1 <= limit <= 100:
        raise HTTPException(400, "limit 必须在 1~100 之间")
    code, market = _sym(symbol)
    try:
        s = _kline_series(code, market, False, want=800)
    except SourceError as e:
        raise HTTPException(502, f"日K取不到：{e}") from None
    bars = _bars_from_rows(s.get("rows") or [])
    if len(bars) < 60:
        raise HTTPException(
            502, f"历史数据不足：有效 {len(bars)} 根，至少 60 根才能回溯信号")
    return {"symbol": code, "market": market, "bars": len(bars),
            **strategy_events_fn(bars, strategy, None, limit, lookahead)}


class ScanReq(BaseModel):
    min_price: float | None = None
    max_price: float | None = None
    min_change_pct: float | None = None
    max_change_pct: float | None = None
    min_volume_ratio: float | None = None
    min_turnover: float | None = None
    max_turnover: float | None = None
    min_market_cap: float | None = None      # 亿元
    max_market_cap: float | None = None
    min_amount: float | None = None          # 亿元
    min_pe: float | None = None
    max_pe: float | None = None
    max_pb: float | None = None
    min_main_inflow: float | None = None     # 万元
    industry: str | None = None
    # ---- 基本面（百分数口径）----
    min_roe: float | None = None
    min_revenue_yoy: float | None = None
    min_profit_yoy: float | None = None
    min_gross_margin: float | None = None
    exclude_st: bool = True
    exclude_new: bool = True
    confirm_patterns: bool = True
    max_candidates: int = Field(40, ge=1, le=120)
    limit: int = Field(30, ge=1, le=200)


@app.post("/api/scan")
def scan_stocks(req: ScanReq):
    filt = Filter(**req.model_dump(
        exclude={"confirm_patterns", "max_candidates", "limit"}
    ))
    try:
        result = run_scan(filt, confirm_patterns=req.confirm_patterns,
                          max_candidates=req.max_candidates, limit=req.limit)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    result["criteria"] = req.model_dump()
    result["as_of"] = _now_bj()
    return result


# ============================ 回测 ============================

class BacktestReq(BaseModel):
    symbol: str
    strategy: str
    params: dict[str, Any] = Field(default_factory=dict)
    initial_cash: float = Field(100_000.0, gt=0)
    train_ratio: float = Field(0.7, gt=0.2, lt=0.9)
    stop_loss_pct: float | None = 0.08
    take_profit_pct: float | None = 0.25
    trailing_stop_pct: float | None = None
    commission_rate: float | None = None
    slippage_bps: float | None = None
    bars: int = Field(500, ge=60, le=1000)


class BacktestBatchReq(BaseModel):
    """同标的 × 多策略。共用一次日K 与一份基准，参数/成本/风控全区间对齐。

    `strategies` 留空 = 跑全部；`params` 按策略名给覆盖（不给就用注册表默认值）。
    """
    symbol: str
    strategies: list[str] = Field(default_factory=list, max_length=8)
    params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    initial_cash: float = Field(100_000.0, gt=0)
    train_ratio: float = Field(0.7, gt=0.2, lt=0.9)
    stop_loss_pct: float | None = 0.08
    take_profit_pct: float | None = 0.25
    trailing_stop_pct: float | None = None
    commission_rate: float | None = None
    slippage_bps: float | None = None
    bars: int = Field(500, ge=60, le=1000)


class BacktestMultiReq(BaseModel):
    """多标的 × 单策略：同一套参数、同一段区间、同一份成本，看谁最适合这个策略。

    为什么必须对齐区间：各标的上市时间不同，若各跑各的窗口，"收益最高"的那只
    很可能只是恰好覆盖了一段单边行情。这里取所有标的日期的**交集**再截取，
    区间对不齐的标的直接标「区间不足」而不是硬跑。
    """
    symbols: list[str] = Field(..., min_length=2, max_length=20)
    strategy: str
    params: dict[str, Any] = Field(default_factory=dict)
    initial_cash: float = Field(100_000.0, gt=0)
    train_ratio: float = Field(0.7, gt=0.2, lt=0.9)
    stop_loss_pct: float | None = 0.08
    take_profit_pct: float | None = 0.25
    trailing_stop_pct: float | None = None
    commission_rate: float | None = None
    slippage_bps: float | None = None
    bars: int = Field(500, ge=60, le=1000)


def _benchmark(bars: list[Bar]) -> dict:
    """同区间买入并持有 —— 回测不跟基准比就没有意义。"""
    close = [b.close for b in bars if b.close]
    if len(close) < 2 or close[0] <= 0:
        return {"buy_hold_return": None, "buy_hold_max_dd": None}
    return {
        "buy_hold_return": round(close[-1] / close[0] - 1, 4),
        "buy_hold_max_dd": None if (x := ind.max_drawdown(close)) is None else round(x, 4),
    }


def _bt_cfg(req: Any) -> tuple[BacktestConfig, CostModel]:
    """成本/风控/样本切分三项配置。单跑与批量共用一份，避免两处默认值漂移。"""
    cost = CostModel()
    if req.commission_rate is not None:
        cost.commission_rate = req.commission_rate
    if req.slippage_bps is not None:
        cost.slippage_bps = req.slippage_bps
    cfg = BacktestConfig(
        initial_cash=req.initial_cash, cost=cost,
        risk=RiskConfig(stop_loss_pct=req.stop_loss_pct,
                        take_profit_pct=req.take_profit_pct,
                        trailing_stop_pct=req.trailing_stop_pct),
        train_ratio=req.train_ratio,
    )
    return cfg, cost


def _bt_bars(s: dict, bars: int) -> list[Bar]:
    """把日K行集转成回测 bar；收盘为空的根直接剔除（不许补 0 冒充真实价格）。"""
    out = _bars_from_rows(s["rows"])[-bars:]
    if len(out) < 60:
        raise HTTPException(400, f"数据不足：{len(out)} 根，至少 60 根")
    return out


@app.post("/api/backtest")
def backtest(req: BacktestReq):
    code, market = _sym(req.symbol)
    if req.strategy not in STRATEGIES:
        raise HTTPException(400, f"未知策略: {req.strategy}；可用: {list(STRATEGIES)}")

    try:
        s = _kline_series(code, market, want=max(req.bars, 500))
    except SourceError as e:
        raise HTTPException(502, f"日K取不到：{e}") from None

    bars = _bt_bars(s, req.bars)

    try:
        fn = build(req.strategy, req.params)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

    cfg, cost = _bt_cfg(req)

    try:
        result = Backtester(code, bars, fn, cfg).run()
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

    bench = _benchmark(bars)
    stats = result.stats
    if stats.get("total_return") is not None and bench["buy_hold_return"] is not None:
        stats["excess_return"] = round(
            stats["total_return"] - bench["buy_hold_return"], 4)

    split_idx = int(len(bars) * req.train_ratio)
    payload = {
        "symbol": code, "strategy": req.strategy,
        "strategy_name": STRATEGIES[req.strategy]["name"],
        "params": req.params,
        "bars": len(bars),
        "range": {"start": bars[0].date, "end": bars[-1].date},
        "split_date": bars[split_idx].date if split_idx < len(bars) else None,
        "source": s["source"],
        "stats": stats,
        "oos_stats": result.oos_stats,
        "benchmark": bench,
        "equity_curve": result.equity_curve,
        "trades": [t.__dict__ for t in result.trades],
        "warnings": result.warnings,
        # 一手成本单独给结构化字段：前端据此给"按一手重跑"的按钮，
        # 而不是从告警文案里正则抠数字。
        "lot": {"blocked": result.lot_blocked, "cost": result.min_lot_cost,
                "cash": result.lot_cash_needed},
        "config": {
            "initial_cash": req.initial_cash, "train_ratio": req.train_ratio,
            "stop_loss_pct": req.stop_loss_pct,
            "take_profit_pct": req.take_profit_pct,
            "trailing_stop_pct": req.trailing_stop_pct,
            "commission_rate": cost.commission_rate,
            "slippage_bps": cost.slippage_bps,
        },
    }

    conn = connect()
    try:
        rid = conn.execute("SELECT coalesce(max(id),0)+1 FROM backtest_runs").fetchone()[0]
        conn.execute(
            "INSERT INTO backtest_runs (id, code, strategy, params_json, config_json,"
            " stats_json, oos_json, warnings, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            [rid, code, req.strategy, json.dumps(req.params, ensure_ascii=False),
             json.dumps(payload["config"], ensure_ascii=False),
             json.dumps(stats, ensure_ascii=False),
             json.dumps(result.oos_stats, ensure_ascii=False),
             " | ".join(result.warnings), _now_bj()],
        )
    finally:
        conn.close()

    payload["run_id"] = rid
    payload["as_of"] = _now_bj()
    return payload


@app.post("/api/backtest/batch")
def backtest_batch(req: BacktestBatchReq):
    """同一只票 × 多个策略，共用一次日K、一份基准、一套成本假设。

    为什么必须共用：各跑各的会出现"区间不同、基准不同、参数不同"的三重不可比，
    表格里排在前面的那只可能只是恰好赶上了一段好行情。
    """
    code, market = _sym(req.symbol)
    keys = req.strategies or list(STRATEGIES)
    unknown = [k for k in keys if k not in STRATEGIES]
    if unknown:
        raise HTTPException(400, f"未知策略: {unknown}；可用: {list(STRATEGIES)}")

    try:
        s = _kline_series(code, market, want=max(req.bars, 500))
    except SourceError as e:
        raise HTTPException(502, f"日K取不到：{e}") from None

    bars = _bt_bars(s, req.bars)
    bench = _benchmark(bars)
    cfg, cost = _bt_cfg(req)
    split_idx = int(len(bars) * req.train_ratio)

    rows = []
    for key in keys:
        # 用注册表默认值补齐后再算、再回传。`build()` 内部也会补，
        # 但响应里必须是**实际生效的完整参数** —— 否则用户从结果里读不到
        # slow=20，想照着复现都复现不出来。
        base = dict(STRATEGIES[key].get("params") or {})
        base.update(req.params.get(key) or {})
        try:
            fn = build(key, base)
            result = Backtester(code, bars, fn, cfg).run()
        except (ValueError, TypeError) as e:
            rows.append({"strategy": key, "strategy_name": STRATEGIES[key]["name"],
                         "params": base, "stats": None, "oos_stats": None,
                         "error": str(e), "warnings": [], "equity": []})
            continue

        stats = result.stats
        if stats.get("total_return") is not None and bench["buy_hold_return"] is not None:
            stats["excess_return"] = round(
                stats["total_return"] - bench["buy_hold_return"], 4)
        rows.append({
            "strategy": key, "strategy_name": STRATEGIES[key]["name"],
            "params": base, "stats": stats, "oos_stats": result.oos_stats,
            "warnings": result.warnings,
            "lot": {"blocked": result.lot_blocked, "cost": result.min_lot_cost,
                "cash": result.lot_cash_needed},
            # 曲线只留日期与权益：归一化交给前端（起点=1），避免后端算两套口径
            "equity": [{"date": p["date"], "equity": p["equity"]}
                       for p in result.equity_curve],
        })

    # 按总收益降序，收益为空/报错的排最后 —— 表格第一行应当是这次最好的那只。
    # 不能用 `x["stats"]["total_return"] or -9`：收益恰好 0 是合法值，会被当成缺失。
    def _rank(x: dict) -> float:
        tr = (x["stats"] or {}).get("total_return")
        return tr if tr is not None else float("-inf")

    rows.sort(key=_rank, reverse=True)

    return {
        "symbol": code, "market": market,
        "bars": len(bars),
        "range": {"start": bars[0].date, "end": bars[-1].date},
        "split_date": bars[split_idx].date if split_idx < len(bars) else None,
        "source": s["source"],
        "benchmark": bench,
        "strategies": rows,
        "config": {
            "initial_cash": req.initial_cash, "train_ratio": req.train_ratio,
            "stop_loss_pct": req.stop_loss_pct,
            "take_profit_pct": req.take_profit_pct,
            "trailing_stop_pct": req.trailing_stop_pct,
            "commission_rate": cost.commission_rate,
            "slippage_bps": cost.slippage_bps,
        },
        "as_of": _now_bj(),
    }


@app.post("/api/backtest/multi")
def backtest_multi(req: BacktestMultiReq):
    """多标的 × 单策略：对齐区间后逐个跑，按收益排序。

    三件事必须一起做，否则这张表就是"谁最近涨得好"的假排名：
    1. **区间取交集** —— 各标的上市/停牌时间不同，窗口不一致就不可比；
    2. **参数与成本共用一份** —— 每只单独调参等于给每只开小灶；
    3. **失败不中断** —— 一只取不到不该让另外 19 只白跑，逐只回报错误。
    """
    if req.strategy not in STRATEGIES:
        raise HTTPException(400, f"未知策略: {req.strategy}；可用: {list(STRATEGIES)}")

    base = dict(STRATEGIES[req.strategy].get("params") or {})
    base.update(req.params or {})
    try:
        fn = build(req.strategy, base)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e)) from None

    cfg, cost = _bt_cfg(req)

    series: dict[str, tuple[str, str, list[Bar], str]] = {}
    errors: list[dict] = []
    for sym in req.symbols:
        try:
            code, market = _sym(sym)
            s = _kline_series(code, market, want=max(req.bars, 500))
            series[sym] = (code, market, _bars_from_rows(s["rows"]), s["source"])
        except (SourceError, HTTPException) as e:
            errors.append({"symbol": sym, "error": f"取不到日K：{e}"})

    if not series:
        raise HTTPException(502, "所有标的的日K都取不到，无法比较")

    # 公共区间：所有标的都覆盖的那一段。取不到交集时退化成各自窗口，
    # 但那时必须明确告诉用户「区间不一致，排名仅供参考」。
    starts = [b[0].date for _, _, b, _ in series.values() if b]
    ends = [b[-1].date for _, _, b, _ in series.values() if b]
    common_start, common_end = max(starts), min(ends)
    aligned = common_start <= common_end

    rows = []
    for sym, (code, market, bars, src) in series.items():
        window = [b for b in bars if common_start <= b.date <= common_end] if aligned else bars
        if len(window) < 60:
            errors.append({"symbol": sym,
                           "error": f"公共区间内只有 {len(window)} 根，至少 60 根"})
            continue
        try:
            result = Backtester(code, window, fn, cfg).run()
        except (ValueError, TypeError) as e:
            errors.append({"symbol": sym, "error": str(e)})
            continue

        bench = _benchmark(window)
        stats = result.stats
        if stats.get("total_return") is not None and bench["buy_hold_return"] is not None:
            stats["excess_return"] = round(stats["total_return"] - bench["buy_hold_return"], 4)
        split_idx = int(len(window) * req.train_ratio)
        rows.append({
            "symbol": sym, "code": code, "market": market,
            "bars": len(window),
            "range": {"start": window[0].date, "end": window[-1].date},
            "split_date": window[split_idx].date if split_idx < len(window) else None,
            "source": src,
            "stats": stats,
            "oos_stats": result.oos_stats,
            "benchmark": bench,
            "warnings": result.warnings,
            "lot": {"blocked": result.lot_blocked, "cost": result.min_lot_cost,
                    "cash": result.lot_cash_needed},
            "equity": [{"date": p["date"], "equity": p["equity"]}
                       for p in result.equity_curve],
        })

    def _rank(x: dict) -> float:
        tr = (x["stats"] or {}).get("total_return")
        return tr if tr is not None else float("-inf")

    rows.sort(key=_rank, reverse=True)

    notes = []
    if not aligned:
        notes.append("各标的日期没有交集，按各自窗口计算，排名仅供参考")
    else:
        notes.append(f"已对齐到 {common_start} ~ {common_end}，所有标的跑同一段")
    notes.append("同一套参数与成本假设，没有逐只调参")

    return {
        "strategy": req.strategy,
        "strategy_name": STRATEGIES[req.strategy]["name"],
        "params": base,
        "rows": rows,
        "errors": errors,
        "aligned": aligned,
        "window": {"start": common_start, "end": common_end} if aligned else None,
        "config": {
            "initial_cash": req.initial_cash, "train_ratio": req.train_ratio,
            "stop_loss_pct": req.stop_loss_pct,
            "take_profit_pct": req.take_profit_pct,
            "trailing_stop_pct": req.trailing_stop_pct,
            "commission_rate": cost.commission_rate,
            "slippage_bps": cost.slippage_bps,
        },
        "notes": notes,
        "as_of": _now_bj(),
    }


@app.get("/api/backtest/runs")
def backtest_runs(limit: int = Query(20, ge=1, le=100)):
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT id, code, strategy, stats_json, oos_json, created_at, warnings,"
            " params_json, config_json"
            " FROM backtest_runs ORDER BY id DESC LIMIT ?", [limit]
        ).fetchall()
    finally:
        conn.close()
    return {"rows": [
        {"id": r[0], "code": r[1], "strategy": r[2],
         "strategy_name": STRATEGIES.get(r[2], {}).get("name", r[2]),
         "stats": json.loads(r[3]) if r[3] else None,
         "oos_stats": json.loads(r[4]) if r[4] else None,
         "created_at": r[5], "warnings": r[6],
         # 参数与配置要回传：只给一行收益数字，用户没法判断"那次是怎么跑的"，
         # 也没法一键复现 —— 历史就成了只能看不能用的摆设。
         "params": json.loads(r[7]) if r[7] else {},
         "config": json.loads(r[8]) if r[8] else {},
         }
        for r in recs
    ]}


# ============================ 择时 ============================

@app.get("/api/timing/market")
def timing_market():
    try:
        return {"breadth": timing.market_breadth(), "as_of": _now_bj()}
    except (SourceError, RuntimeError) as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/timing/index")
def timing_index(symbol: str = "sh000001"):
    code, market = _sym(symbol)
    try:
        return timing.index_timing(code, market)
    except (SourceError, RuntimeError) as e:
        raise HTTPException(502, str(e)) from None


# ============================ 自选池 ============================

class WatchAdd(BaseModel):
    code: str
    note: str | None = None
    group_name: str = "默认"
    bucket: str = ""


class WatchPatch(BaseModel):
    group_name: str | None = None
    bucket: str | None = None
    note: str | None = None


@app.get("/api/watchlist")
def watchlist_get():
    """自选池。**股票、场内 ETF/LOF、场外基金同池**（统一 key 区分）。

    价格口径按类别分开：场内外走报价，场外走最新净值 —— 两类都回
    `price` / `change_pct` 两个同名字段，前端不用为基金写第二套渲染。
    """
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT code, market, kind, name, note, added_at, group_name, bucket "
            "FROM watchlist ORDER BY added_at"
        ).fetchall()
    finally:
        conn.close()

    exch = [(r[0], r[1]) for r in recs if (r[1] or "sh") in ("sh", "sz", "bj")]
    quotes: dict[str, dict] = {}
    quote_error = None
    quote_note = None
    missing: list[str] = []
    if exch:
        try:
            q = sources.fetch_quotes([f"{m}{c}" for c, m in exch])
            quotes = {r["code"]: r for r in q["rows"]}
            missing = q["missing"]
            quote_note = q.get("note")
        except SourceError as e:
            quote_error = str(e)

    rows = []
    for code, market, kind, name, note, added_at, group, bucket in recs:
        market = market or "sh"
        kind = kind if kind and kind != "stock" else sources.classify_kind(code, market)
        key = f"{market}{code}"
        if market == "of":
            try:
                d = funds.otc_detail(code)
                pts = d["nav"]["points"]
                price = d["nav"]["latest"]
                chg = pts[-1].get("ret") if pts else None
                name = name or d.get("name")
                live = True
            except (SourceError, ValueError):
                price, chg, live = None, None, False
            rows.append({
                "key": key, "code": code, "market": market, "kind": kind,
                "name": name, "note": note, "added_at": added_at,
                "group_name": group or "默认", "bucket": bucket or "",
                "price": price, "change_pct": chg,
                "change": None, "turnover": None, "volume_ratio": None,
                "pe": None, "amount": None, "main_inflow": None,
                "price_label": "净值", "quoted": live,
            })
            continue
        q = quotes.get(code) or {}
        rows.append({
            "key": key, "code": code, "market": market, "kind": kind,
            "name": name or q.get("name"), "note": note, "added_at": added_at,
            "group_name": group or "默认", "bucket": bucket or "",
            "price": q.get("price"),
            "change_pct": q.get("change_pct"), "change": q.get("change"),
            "turnover": q.get("turnover"), "volume_ratio": q.get("volume_ratio"),
            "pe": q.get("pe"), "amount": q.get("amount"),
            "main_inflow": q.get("main_inflow"),
            "price_label": "最新价", "quoted": bool(q),
        })
    return {"rows": rows, "quote_error": quote_error, "quote_note": quote_note,
            "missing": missing, "as_of": _now_bj()}


@app.post("/api/watchlist")
def watchlist_add(req: WatchAdd):
    """加自选。`code` 接受 `600519` / `sh600519` / `of000001` / 6 位基金代码。"""
    raw = req.code.strip().lower()
    kind_hint = None
    if re.fullmatch(r"\d{6}", raw):
        # 纯 6 位：先按场内查（股票/ETF/LOF 通吃），查不到再当基金
        inst = sources.parse_instrument(raw)
        try:
            sources.fetch_quote(inst.code, inst.market)
        except (SourceError, ValueError):
            hits = [h for h in funds.search_funds(raw, 3) if h["code"] == raw]
            if hits:
                inst = sources.Instrument(hits[0]["code"], hits[0]["market"],
                                          hits[0]["kind"])
                kind_hint = hits[0]["kind"]
    else:
        try:
            inst = sources.parse_instrument(raw)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    kind = kind_hint or sources.classify_kind(inst.code, inst.market)
    name = None
    try:
        name = _fund_or_quote_name(inst.code, inst.market, kind)
    except (SourceError, ValueError):
        pass      # 名称取不到就留空，不阻断入库（代码本身已校验）
    conn = connect()
    try:
        exists = conn.execute(
            "SELECT count(*) FROM watchlist WHERE code=? AND market=?",
            [inst.code, inst.market]).fetchone()[0]
        if exists:
            return {"ok": True, "key": inst.key, "code": inst.code,
                    "market": inst.market, "already": True}
        conn.execute(
            "INSERT INTO watchlist (code, market, kind, name, note, added_at, group_name, bucket)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [inst.code, inst.market, kind, name, req.note, _now_bj(), req.group_name, req.bucket],
        )
    finally:
        conn.close()
    return {"ok": True, "key": inst.key, "code": inst.code, "market": inst.market,
            "kind": kind, "name": name, "already": False}


@app.patch("/api/watchlist/{key}")
def watchlist_patch(key: str, req: WatchPatch):
    """更新自选标的分组 / 四笔钱标签 / 备注。"""
    try:
        inst = sources.parse_instrument(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    sets = []
    params: list[Any] = []
    if req.group_name is not None:
        sets.append("group_name=?")
        params.append(req.group_name.strip() or "默认")
    if req.bucket is not None:
        sets.append("bucket=?")
        params.append(req.bucket.strip())
    if req.note is not None:
        sets.append("note=?")
        params.append(req.note)
    if not sets:
        return {"ok": True, "updated": 0}
    params.extend([inst.code, inst.market])
    conn = connect()
    try:
        n = conn.execute(
            f"UPDATE watchlist SET {', '.join(sets)} WHERE code=? AND market=?",
            params,
        ).rowcount
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, f"{key} 不在自选池中")
    return {"ok": True, "key": inst.key}


@app.delete("/api/watchlist/{key}")
def watchlist_del(key: str):
    try:
        inst = sources.parse_instrument(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    conn = connect()
    try:
        n = conn.execute("DELETE FROM watchlist WHERE code=? AND market=?",
                         [inst.code, inst.market]).rowcount
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, f"自选池里没有 {key}")
    return {"ok": True, "key": inst.key, "deleted": n}


# ============================ 基金（场内 + 场外） ============================
#
# 为什么基金要**独立于个股**又共用一套指标：基金没有"分时竞价""龙虎榜"，
# 但它的净值序列、回撤、夏普、阶段收益与个股是同一套算法（analytics.py）。
# 所以这里只做"取数形状适配"，指标一律复用，避免同一个概念两处实现。

@app.get("/api/fund/{key}")
def fund_detail(key: str):
    """基金详情。`key`：场外 `of000001`，场内 `sh510300` / `sz159915`。

    场外只认显式 `of` 前缀（`000001` 会被当成平安银行），
    这条规则写在 `sources.parse_instrument` 里，这里不重复判断。
    """
    try:
        return funds.fund_detail(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


def _fund_code(key: str) -> tuple[str, str]:
    """基金 key → (code, market)。四只新端点共用，错误一律 400。

    场内 ETF / LOF 也允许：它们的 F10 档案同样有行业配置与费率表，
    只是「盘中测算」对场内基金没什么意义（场内自己有实时价格）。
    不在这里按类别挡，交给各函数自己判「适用/不适用」。
    """
    try:
        inst = sources.parse_instrument(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if inst.kind not in (KIND_FUND_OTC, KIND_ETF, KIND_LOF):
        raise HTTPException(400, f"{key} 不是基金（类别 {_type_label(inst.kind)}）")
    return inst.code, inst.market


@app.get("/api/fund/{key}/industry")
def fund_industry(key: str, quarters: int = Query(4, ge=1, le=8)):
    """基金行业配置（穿透到行业）+ 集中度。

    债券基金没有这项：返回 `applicable=false` 与原因，不是空表 ——
    空表在界面上长得跟「这只基金一个行业都没配」一模一样。
    """
    code, market = _fund_code(key)
    try:
        out = funds.industry_allocation(code, quarters)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"key": key, "code": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/fund/{key}/fees")
def fund_fees(key: str):
    """申购/赎回费率阶梯 + 「买 1 万扣多少」示例。"""
    code, market = _fund_code(key)
    try:
        out = funds.fee_ladder(code)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"key": key, "code": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/fund/{key}/estimate")
def fund_estimate(key: str):
    """场外基金的「重仓股加权涨跌」——**不是**官方净值估算。

    官方盘中估值已被源方停用（`fundgz` 端点返回 404 页面、基金页的估算块
    被整段注释），所以这里算的是另一件事，字段名也照实叫 `est_change_pct`，
    并在 notes 里写清覆盖度与两个边界。
    """
    code, market = _fund_code(key)
    try:
        out = funds.intraday_estimate(code)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"key": key, "code": code, "market": market, **out, "as_of": _now_bj()}


@app.get("/api/funds/rank")
def fund_rank(
    fund_type: str = Query("all", pattern="^(all|gp|hh|zq|zs|qdii|lof|etf)$"),
    sort: str = Query("1nzf"),
    order: str = Query("desc", pattern="^(desc|asc)$"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    """基金排行。`fund_type`：all/gp 股票/hh 混合/zq 债券/zs 指数/qdii/lof/etf。"""
    try:
        rows = funds.fetch_rank(fund_type, sort, order, page, size)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"fund_type": fund_type, "sort": sort, "order": order,
            "page": page, "returned": len(rows), "rows": rows,
            "as_of": _now_bj()}


# ============================ 资金面 ============================

@app.get("/api/flow/board")
def flow_board(limit: int = Query(20, ge=1, le=50)):
    """资金面总览：北向 / 龙虎榜 / 大宗交易 / 机构调研。

    每个板块独立容错（`flow.flow_board` 内部 try），一块源挂了不影响其他块。
    """
    return flow.flow_board(limit)


@app.get("/api/flow/stock/{symbol}")
def flow_stock(symbol: str, days: int = Query(20, ge=5, le=60)):
    """个股资金流（主力/超大单/大单/中单/小单，**单位元**）。

    单位是元不是万元：前端用 `money()` 自动降成亿/万，
    后端固定元才能让「主力净额」和「组合市值」这类数字同口径可比。
    """
    code, market = _sym(symbol)
    try:
        out = flow.stock_flow(code, market, days)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    # `code`/`symbol` 一并回出：前端和契约校验脚本都按 `code` 认标的，
    # 缺了就只能靠调用方自己记住请求参数，多一个视图就多一处可能对不上。
    return {"code": code, "symbol": f"{market}{code}", **out}


@app.get("/api/flow/etf")
def flow_etf():
    """宽基 ETF 的价格/成交额变化 —— **大额申购痕迹的代理**，不是官方持仓。"""
    try:
        return flow.broad_etf_shares()
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/flow/holders/{symbol}")
def flow_holders(symbol: str, size: int = Query(10, ge=3, le=20)):
    """十大流通股东（含国家队席位标记）。

    为什么必须单独开这个端点：`flow.major_holders` 早就写好了，但一直没接到
    HTTP 上 —— 于是「资金面」页让用户"去个股页查十大股东"，而个股页里根本没这块。
    数据在、能力在、入口不在，就是最典型的孤岛。这条端点 + 个股页的
    「股东与国家队」面板才算把这条路径接通。

    `end_date` 必须回传：定期报告口径**滞后一个季度**，不写清是哪一期，
    用户会把三个月前的持仓当成最新披露。
    """
    code, market = _sym(symbol)
    if market == sources.MARKET_OTC:
        # 场外基金没有"十大流通股东"概念（只有基金份额持有人结构），
        # 明确报错而不是回空表 —— 空表会被读成"这只没有机构持有"。
        raise HTTPException(400, "场外基金没有十大流通股东，请查基金持仓")
    try:
        out = flow.major_holders(code, market, size)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    return {"code": code, "symbol": f"{market}{code}", **out}


# ============================ 估值 / 股债性价比 ============================

@app.get("/api/valuation/yield")
def val_yield(days: int = Query(60, ge=1, le=500)):
    """中美国债收益率曲线（含 10Y-2Y 期限利差、中美利差）。"""
    try:
        return valuation.bond_yield(days)
    except valuation.ValuationError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/valuation/indices")
def val_indices(limit: int = Query(100, ge=1, le=300)):
    """全部指数的估值分位分布 + 明细（低估在前）。"""
    try:
        return valuation.index_valuation_list(limit)
    except valuation.ValuationError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/valuation/index/{code}")
def val_index(code: str):
    try:
        return valuation.index_valuation(code)
    except valuation.ValuationError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/valuation/spread")
def val_spread():
    """股债性价比：1/PE − 10Y 国债。"""
    try:
        return valuation.equity_bond_spread()
    except valuation.ValuationError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/valuation/stock/{symbol}")
def val_stock(symbol: str, days: int = Query(1250, ge=250, le=3000)):
    """个股 PE/PB 的自身历史分位（默认近 5 年）。"""
    code, market = _sym(symbol)
    try:
        return valuation.stock_valuation(code, market, days)
    except valuation.ValuationError as e:
        raise HTTPException(502, str(e)) from None


# ============================ 组合（持仓账本 + 评估） ============================

class HoldingIn(BaseModel):
    code: str
    market: str = ""            # 留空则按代码前缀推断（6→sh, 0/3/1→sz）
    kind: str = ""              # 留空则按代码段判定（stock/etf/lof/fund_otc）
    shares: float = Field(..., gt=0)
    cost: float = Field(..., ge=0)
    name: str | None = None
    note: str | None = None


class PortfolioEvalReq(BaseModel):
    """不落库的即时试算 —— 用户想"如果我这样配会怎样"时不必先记账。"""
    holdings: list[HoldingIn]
    days: int = Field(150, ge=60, le=500)


def _norm_holding(h: HoldingIn) -> dict:
    """把请求里的持仓标准化成 `{code, market, kind}`。

    允许三种写法，前端从哪个入口过来都能直接用：
      1. `{"code": "of000001"}`          —— 搜索/详情页拿到的 key
      2. `{"code": "000001", "kind": "fund_otc"}` —— 显式类别（自动补 of 前缀）
      3. `{"code": "600519"}`            —— 纯代码，按前缀推断市场
    """
    raw = h.code.strip().lower()
    if h.market:
        code = raw[-6:]
        return {"code": code, "market": h.market,
                "kind": h.kind or sources.classify_kind(code, h.market),
                "shares": h.shares, "cost": h.cost, "name": h.name}
    if h.kind == KIND_FUND_OTC and not raw.startswith("of"):
        raw = "of" + raw[-6:]
    inst = sources.parse_instrument(raw)
    return {"code": inst.code, "market": inst.market,
            "kind": h.kind or inst.kind, "shares": h.shares, "cost": h.cost,
            "name": h.name}


@app.post("/api/portfolio/evaluate")
def portfolio_evaluate(req: PortfolioEvalReq):
    """即时评估一组持仓（不落库）。混合股票/ETF/场外基金。"""
    hs = [_norm_holding(h) for h in req.holdings]
    try:
        out = portfolio.evaluate(hs, days=req.days)
    except (SourceError, ValueError) as e:
        raise HTTPException(502, str(e)) from None
    try:
        out["valuation"] = valuation.portfolio_valuation(out["positions"])
    except valuation.ValuationError as e:
        out["valuation"] = {"error": str(e)}
    return out


@app.get("/api/portfolio")
def portfolio_get(days: int = Query(150, ge=60, le=500)):
    """读本地持仓账本并评估。账本是本机的，不外传。"""
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT code, market, kind, name, shares, cost, note, updated_at "
            "FROM portfolio ORDER BY updated_at"
        ).fetchall()
    finally:
        conn.close()
    hs = [{"code": r[0], "market": r[1], "kind": r[2], "name": r[3],
           "shares": r[4], "cost": r[5]} for r in recs]
    out = portfolio.evaluate(hs, days=days)
    try:
        out["valuation"] = valuation.portfolio_valuation(out["positions"])
    except valuation.ValuationError as e:
        out["valuation"] = {"error": str(e)}
    out["holdings_count"] = len(hs)
    return out


@app.post("/api/portfolio")
def portfolio_upsert(h: HoldingIn):
    """新增/修改一条持仓（按 code+market 覆盖）。"""
    d = _norm_holding(h)
    try:
        doc = _fund_or_quote_name(d["code"], d["market"], d["kind"])
    except (SourceError, ValueError):
        doc = None       # 名称取不到不阻断入库，代码本身已校验
    conn = connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO portfolio "
            "(code, market, kind, name, shares, cost, note, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            [d["code"], d["market"], d["kind"], h.name or doc,
             h.shares, h.cost, h.note, _now_bj()],
        )
    finally:
        conn.close()
    return {"ok": True, **d, "name": h.name or doc}


@app.delete("/api/portfolio/{key}")
def portfolio_del(key: str):
    try:
        inst = sources.parse_instrument(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    conn = connect()
    try:
        n = conn.execute("DELETE FROM portfolio WHERE code=? AND market=?",
                         [inst.code, inst.market]).rowcount
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, f"持仓里没有 {key}")
    return {"ok": True, "key": inst.key, "deleted": n}


# ============================ 交易账本 ============================
#
# 与「我的组合」分工：组合回答"我现在持有什么、这套配置怎么样"，
# 账本回答"我做过什么、卖掉的赚了多少、业绩曲线怎么走过来的"。
# 两份数据不互相覆盖 —— 组合允许用户只填份额与成本（很多人懒得记账），
# 账本则需要完整流水；两者都能独立成立。


class TradeIn(BaseModel):
    book: str = Field("real", description="real 实盘 / paper 模拟")
    trade_date: str = Field(..., description="成交日 YYYY-MM-DD")
    code: str = Field(..., description="6 位代码，或 sh/sz/bj/of 前缀")
    market: str = ""
    kind: str = ""
    name: str | None = None
    side: str = Field(..., description="buy / sell / dividend / split")
    # 送转记录没有价格（存 0），所以这里必须是 ge 而不是 gt：
    # 真正的"价格必须大于 0"在 journal.normalize_trade 里按方向分别校验。
    price: float = Field(0, ge=0)
    shares: float = Field(..., gt=0, description="成交数量 / 参与分红份额 / 新增份额")
    fee: float = Field(0, ge=0)
    strategy: str | None = None
    note: str | None = None


@app.get("/api/journal")
def journal_ledger(book: str = Query("real"), days: int = Query(420, ge=60, le=1200)):
    """一本账的全貌：持仓、已实现、TWR 曲线、基准、策略归因。"""
    if book not in journal.BOOKS:
        raise HTTPException(400, f"账本只能是 {'/'.join(journal.BOOKS)}")
    try:
        return journal.ledger(book, days=days)
    except journal.JournalError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/journal/trades")
def journal_trades(book: str = Query("real")):
    if book not in journal.BOOKS:
        raise HTTPException(400, f"账本只能是 {'/'.join(journal.BOOKS)}")
    rows = journal.list_trades(book)
    return {"book": book, "trades": rows, "count": len(rows)}


@app.post("/api/journal/trades")
def journal_add(req: TradeIn):
    """记一笔成交。超卖当场拒绝并说明差多少，不做"部分成交"糊过去。"""
    body = req.model_dump()
    if req.market:
        body["code"] = f"{req.market}{req.code.strip().lower()[-6:]}"
    try:
        t = journal.add_trade(body)
    except journal.JournalError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True, "trade": t}


@app.post("/api/journal/import")
def journal_import(req: dict):
    """导入对账单（CSV）。逐行校验、逐行入库，坏行只跳过自己不连累别人。"""
    book = str(req.get("book") or "real").strip().lower()
    text = str(req.get("text") or "")
    if book not in journal.BOOKS:
        raise HTTPException(400, f"账本只能是 {'/'.join(journal.BOOKS)}")
    if not text.strip():
        raise HTTPException(400, "内容为空：请粘贴对账单 CSV 或选择文件")
    try:
        return journal.import_statement(text, book)
    except journal.JournalError as e:
        raise HTTPException(400, str(e)) from None


@app.delete("/api/journal/trades/{trade_id}")
def journal_delete(trade_id: int, book: str = Query("real")):
    n = journal.delete_trade(trade_id, book)
    if not n:
        raise HTTPException(404, f"{book} 账本里没有 id={trade_id} 的成交")
    return {"ok": True, "deleted": n}


def _fund_or_quote_name(code: str, market: str, kind: str) -> str | None:
    """统一取名称：场外基金走名录（便宜），其余走报价/批量元信息。"""
    if kind == "fund_otc" or market == "of":
        rows = funds.search_funds(code, 1)
        return rows[0]["name"] if rows and rows[0]["code"] == code else None
    meta = sources.fetch_meta_batch([(code, market)])
    return (meta.get(f"{market}{code}") or {}).get("name")


# ============================ 市场位置 ============================
#
# 与「择时」（timing.py，看单只标的的均线/MACD）分工不同：
# 这里回答的是"整个市场现在处在什么位置、历史上的同类位置之后发生了什么"，
# 输出的是分位与胜率，不是买卖信号。

@app.get("/api/regime/position")
def regime_position():
    """市场位置：底部灯 + 股债性价比 + 风格轮动。"""
    try:
        out = regime.position()
    except regime.RegimeError as e:
        raise HTTPException(502, str(e)) from None
    out["as_of"] = _now_bj()[:10]
    return out


@app.get("/api/regime/lights")
def regime_lights():
    """只看六盏底部件。单灯失败不影响其余灯。"""
    try:
        return regime.bottom_lights()
    except regime.RegimeError as e:
        raise HTTPException(502, str(e)) from None


# ============================ 基金筛选与组合 ============================

class FundCompareReq(BaseModel):
    keys: list[str] = Field(..., min_length=1, max_length=5)


class DcaReq(BaseModel):
    key: str
    start: str
    end: str
    amount: float = Field(1000.0, gt=0)
    freq: str = Field("monthly", pattern="^(monthly|weekly|daily)$")
    mode: str = Field("fixed", pattern="^(fixed|value_avg)$")
    take_profit: float | None = Field(None, gt=0, lt=5)
    add_on_drop: float | None = Field(None, gt=0, lt=0.5)
    add_amount: float | None = Field(None, gt=0)


@app.get("/api/funds/screen4433")
def funds_screen4433(
    fund_type: str = Query("gp", pattern="^(gp|hh|zq|zs|qdii|lof|etf)$"),
    limit: int = Query(60, ge=1, le=200),
):
    """4433 法则筛选（同类内名次，不跨类型比较）。"""
    try:
        out = funds.screen_4433(fund_type, limit)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    out["as_of"] = _now_bj()
    return out


@app.post("/api/funds/compare")
def funds_compare(req: FundCompareReq):
    """多只基金并排：共同交易日对齐后的归一净值 + 指标 + 同类排名。"""
    try:
        return funds.compare_funds(req.keys)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.post("/api/fund/dca")
def fund_dca(req: DcaReq):
    """定投回测。年化用 IRR（资金加权）。"""
    try:
        return funds.dca_backtest(
            req.key, req.start, req.end, req.amount, req.freq, req.mode,
            req.take_profit, req.add_on_drop, req.add_amount)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.post("/api/funds/cache/clear")
def funds_cache_clear():
    """清空基金详情缓存（换了数据口径或怀疑脏数据时用）。"""
    funds.clear_cache()
    return {"ok": True}


# ============================ P15 App 融合：市场 / 基金雷达 / 工作台 ============================

@app.get("/api/market/calendar")
def api_market_calendar():
    """A 股交易日历与当前开闭市状态。"""
    return timing.trading_calendar_status()


@app.get("/api/market/long-term")
def api_market_long_term(window: int = Query(250, ge=60, le=500)):
    """长周期分位：主要宽基/红利指数近 N 日价格位置横比。"""
    return regime.long_term_percentile(window=window)


@app.get("/api/etf/sentiment-cycle")
def api_etf_sentiment_cycle(code: str = Query("510300"), days: int = Query(120, ge=30, le=360)):
    """ETF 情绪周期（二级市场价格 + 主力资金流同轴对齐）。"""
    try:
        return fund_radar.etf_sentiment_cycle(code=code, days=days)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/etf/share-flow")
def api_etf_share_flow(bucket: str = Query("broad")):
    """ETF 一级市场规模与份额概览（宽基 / 汇金观察篮子）。"""
    return fund_radar.etf_share_flow(bucket=bucket)


@app.get("/api/funds/radar/scan")
def api_funds_radar_scan(
    mode: str = Query("inflection"),
    scope: str = Query("etf_active"),
    min_run: int | None = Query(None, ge=1, le=10),
    limit: int = Query(40, ge=5, le=100),
):
    """四大基金技术扫描：inflection（拐点）/ trend（趋势）/ volume（量势）/ macd（背离）。"""
    wl_items = None
    if scope == "watchlist":
        conn = connect()
        try:
            recs = conn.execute("SELECT code, market, name FROM watchlist").fetchall()
            wl_items = [{"code": r[0], "market": r[1], "name": r[2]} for r in recs]
        finally:
            conn.close()
    try:
        return fund_radar.scan_funds(
            mode=mode, scope=scope, min_run=min_run, limit=limit, watchlist_items=wl_items
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/funds/radar/active")
def api_funds_radar_active(
    sort_by: str = Query("amount"),
    limit: int = Query(60, ge=10, le=150),
):
    """场内基金活跃榜。"""
    try:
        return fund_radar.active_funds(sort_by=sort_by, limit=limit)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/funds/radar/premium")
def api_funds_radar_premium(limit: int = Query(60, ge=10, le=120)):
    """场内基金溢价机会（ETF/LOF/QDII 折溢价雷达）。"""
    try:
        return fund_radar.premium_radar(limit=limit)
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/funds/radar/quota")
def api_funds_radar_quota(
    region: str | None = Query(None),
    status: str | None = Query(None),
    sort_by: str = Query("quota_asc"),
    refresh: bool = Query(False),
    limit: int = Query(80, ge=20, le=120),
):
    """额度宝：全量 QDII 单日申购额度监控 + 本地快照异动提醒。"""
    conn = connect()
    try:
        return fund_radar.quota_bao(
            conn, region=region, status=status, sort_by=sort_by,
            refresh=refresh, limit=limit,
        )
    except SourceError as e:
        raise HTTPException(502, str(e)) from None
    finally:
        conn.close()


@app.get("/api/workbench/summary")
def api_workbench_summary():
    """工作台聚合驾驶舱：交易日历 + 双温度 + 自选/持仓/策略计数 + 未读信号 + 额度异动。"""
    cal = timing.trading_calendar_status()
    conn = connect()
    try:
        wl_count = conn.execute("SELECT count(*) FROM watchlist").fetchone()[0]
        pos_count = conn.execute("SELECT count(*) FROM portfolio").fetchone()[0]
        unread_signals = conn.execute("SELECT count(*) FROM signal_log WHERE is_read = 0").fetchone()[0]
        recent_signals = conn.execute(
            "SELECT id, created_at, code, market, kind, name, strategy, action, price, reason, is_read "
            "FROM signal_log ORDER BY id DESC LIMIT 15"
        ).fetchall()
        today = datetime.now(BJ).strftime("%Y-%m-%d")
        quota_cached = conn.execute(
            "SELECT count(*) FROM quota_snapshots WHERE snap_date = ?", [today]
        ).fetchone()[0]
    finally:
        conn.close()

    breadth = None
    greed = None
    try:
        rows = sources.fetch_all_a_shares()
        breadth = timing.breadth_from_rows(rows)
        greed = timing.greed_temperature(breadth)
    except Exception:
        pass

    return {
        "as_of": _now_bj(),
        "calendar": cal,
        "breadth": breadth,
        "greed": greed,
        "kpi": {
            "watchlist_count": wl_count,
            "portfolio_count": pos_count,
            "strategy_count": len(STRATEGIES),
            "unread_signals": unread_signals,
            "quota_cached_today": quota_cached,
        },
        "recent_signals": [
            {
                "id": r[0], "created_at": r[1], "code": r[2], "market": r[3],
                "key": f"{r[3]}{r[2]}", "kind": r[4], "name": r[5],
                "strategy": r[6], "action": r[7], "price": r[8],
                "reason": r[9], "is_read": bool(r[10]),
            }
            for r in recent_signals
        ],
    }


@app.get("/api/workbench/signals")
def api_workbench_signals(limit: int = Query(50, ge=10, le=200)):
    """工作台信号历史流。"""
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT id, created_at, code, market, kind, name, strategy, action, price, reason, is_read "
            "FROM signal_log ORDER BY id DESC LIMIT ?",
            [limit],
        ).fetchall()
    finally:
        conn.close()
    return {
        "rows": [
            {
                "id": r[0], "created_at": r[1], "code": r[2], "market": r[3],
                "key": f"{r[3]}{r[2]}", "kind": r[4], "name": r[5],
                "strategy": r[6], "action": r[7], "price": r[8],
                "reason": r[9], "is_read": bool(r[10]),
            }
            for r in recs
        ]
    }


@app.post("/api/workbench/signals/scan")
def api_workbench_signals_scan():
    """扫描自选池内标的，命中拐点/趋势/量势/MACD 信号后写入信号日志。"""
    conn = connect()
    try:
        recs = conn.execute("SELECT code, market, kind, name FROM watchlist").fetchall()
        wl = [{"code": r[0], "market": r[1], "kind": r[2], "name": r[3]} for r in recs]
        max_id_row = conn.execute("SELECT coalesce(max(id), 0) FROM signal_log").fetchone()
        next_id = int(max_id_row[0]) + 1
        created = []
        now_s = _now_bj()
        for mode, label in (("inflection", "拐点"), ("trend", "趋势"), ("macd", "MACD背离")):
            res = fund_radar.scan_funds(mode=mode, scope="watchlist", watchlist_items=wl, limit=30)
            for hit in res.get("rows") or []:
                conn.execute(
                    "INSERT INTO signal_log VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    [next_id, now_s, hit["code"], hit["market"], "etf",
                     hit["name"], label, hit["signal"], hit.get("price"), hit.get("reason")],
                )
                created.append({"id": next_id, **hit, "strategy": label})
                next_id += 1
    finally:
        conn.close()
    return {"ok": True, "scanned": len(wl), "generated": len(created), "rows": created}


@app.post("/api/workbench/signals/read")
def api_workbench_signals_read():
    """将全部信号标记为已读。"""
    conn = connect()
    try:
        conn.execute("UPDATE signal_log SET is_read = 1 WHERE is_read = 0")
    finally:
        conn.close()
    return {"ok": True}


# ============================ Value300 全量移植 ============================

@app.get("/api/v300/toolbox")
def api_v300_toolbox():
    return {"tools": value300.TOOLBOX_13}


@app.get("/api/v300/industry-breadth")
def api_v300_industry_breadth():
    return value300.industry_breadth()


@app.get("/api/v300/lof-arbitrage")
def api_v300_lof_arbitrage(limit: int = Query(50, ge=10, le=500)):
    return value300.lof_arbitrage(limit=limit)


@app.get("/api/v300/convertible-bonds")
def api_v300_cb(limit: int = Query(50, ge=10, le=500)):
    return value300.convertible_bonds(limit=limit)


@app.get("/api/resilience/health")
def api_resilience_health():
    """全平台数据源健康度、熔断状态与 DuckDB 备灾快照库统计。"""
    return {"providers": resilience.health_snapshot(), "cache": resilience.cache_stats()}


@app.post("/api/resilience/cache/clear")
def api_resilience_cache_clear(prefix: str | None = None):
    """清空本地备灾缓存，强制下次请求从实时上游拉取。"""
    removed = resilience.clear_cache(prefix)
    return {"ok": True, "removed": removed}


@app.get("/api/v300/macro")
def api_v300_macro():
    return value300.macro_overview()


@app.get("/api/v300/macro/detail")
def api_v300_macro_detail(
    item: str = Query("a_stock"),
    years: int = Query(10, ge=1, le=10),
    metric: str = Query("pe"),
):
    return value300.macro_detail(item=item, years=years, metric=metric)


@app.get("/api/v300/tool/{tool_id}")
def api_v300_tool(
    tool_id: str,
    symbol: str = Query("510300"),
    org_type: str = Query("all"),
):
    return value300.toolbox_data(tool_id, symbol=symbol, org_type=org_type)


@app.get("/api/v300/chains")
def api_v300_chains():
    return value300.industry_chains()


@app.get("/api/v300/chains/detail")
def api_v300_chain_detail(chain_id: int = Query(...)):
    return value300.industry_chain_detail(chain_id)


@app.get("/api/v300/heatmap")
def api_v300_heatmap(kind: str = Query("stock"), limit: int = Query(80, ge=10, le=120)):
    return value300.market_heatmap(kind=kind, limit=limit)


@app.get("/api/v300/quotes/etfs")
def api_v300_quotes_etfs(
    category_1: str = Query(""),
    category_2: str = Query(""),
    q: str = Query(""),
    limit: int = Query(200, ge=20, le=600),
):
    return value300.etfs_quote_list(category_1=category_1, category_2=category_2, q=q, limit=limit)


@app.get("/api/v300/quotes/stocks")
def api_v300_quotes_stocks(
    market: str = Query("industries"),
    q: str = Query(""),
    level1: str = Query(""),
    limit: int = Query(150, ge=20, le=300),
):
    return value300.stocks_quote_hub(market=market, q=q, level1=level1, limit=limit)


@app.get("/api/v300/quotes/funds")
def api_v300_quotes_funds(
    fund_type: str = Query(""),
    q: str = Query(""),
    limit: int = Query(120, ge=20, le=300),
):
    return value300.otc_funds_list(fund_type=fund_type, q=q, limit=limit)


@app.get("/api/v300/breakfast")
def api_v300_breakfast():
    return value300.cjzc_breakfast()


@app.get("/api/v300/articles")
def api_v300_articles(limit: int = Query(30, ge=5, le=80)):
    return value300.articles_and_blogs(limit=limit)


@app.get("/api/v300/news")
def api_v300_news(limit: int = Query(30, ge=10, le=80)):
    return value300.news_feed(limit=limit)


@app.get("/api/v300/raw")
def api_v300_raw(path: str = Query(...), p: str = Query("", description="原始查询串，如 limit=750&symbol=510300")):
    """透传 value300 原始接口（含重试 + DuckDB 快照回放）。前端按站点原逻辑处理数据。"""
    from fastapi.responses import JSONResponse
    params = dict(x.split("=", 1) for x in p.split("&") if "=" in x)
    try:
        data = value300.raw_proxy(path, params)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    return JSONResponse(data)
