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
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import indicators as ind
from . import sources, timing
from .backtest import BacktestConfig, Bar, Backtester, CostModel, RiskConfig
from .db import connect, db_path, migrate
from .scanner import Filter
from .scanner import scan as run_scan
from .sources import FS_ALL_A, SourceError, fetch_kline_daily, fqt_of, parse_symbol
from .strategies import STRATEGIES, build, last_signals

VERSION = "0.2.1"
BJ = timezone(timedelta(hours=8))

app = FastAPI(title="InsightTerminal", version=VERSION)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


@app.on_event("startup")
def _startup():
    conn = connect()
    try:
        done = migrate(conn)
        if done:
            print(f"[migrate] applied: {done}")
    finally:
        conn.close()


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

    checks: list[tuple[str, Any]] = [
        ("日K · 600519", _kline_check),
        ("全市场快照", _snapshot_check),
        ("指数", lambda: {"个": len(sources.fetch_indices())}),
        ("行业板块", lambda: _sectors_check("industry")),
        ("概念板块", lambda: _sectors_check("concept")),
        ("场内基金", _funds_check),
        ("分时 · 600519", lambda: {"点": len(sources.fetch_minute("600519", "sh"))}),
        ("实时报价 · 600519", lambda: {"价": sources.fetch_quote("600519", "sh")["price"]}),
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
    """市场总览：指数 + 情绪 + 涨跌幅榜 + 板块 + 基金。

    涨跌幅榜与情绪温度**共用同一份全市场快照**（同源），
    任一块失败给 null + error，不伪装成空列表。
    """
    out: dict[str, Any] = {"as_of": _now_bj()}

    try:
        out["indices"] = sources.fetch_indices()
        out["indices_error"] = None
    except SourceError as e:
        out["indices"], out["indices_error"] = None, str(e)

    rows: list[dict] = []
    snap_err: str | None = None
    try:
        rows = sources.fetch_all_a_shares()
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

    for key, fn in (
        ("sectors_industry", lambda: sources.sectors_block("industry", 12)),
        ("sectors_concept", lambda: sources.sectors_block("concept", 12)),
        ("funds", lambda: sources.funds_block(12)),
    ):
        try:
            out[key] = fn()
            out[f"{key}_error"] = None
        except SourceError as e:
            out[key], out[f"{key}_error"] = None, str(e)

    info = sources.snapshot_info()
    out["snapshot"] = info
    if rows and not info["complete"]:
        # 残缺样本绝不能冒充"全市场"：涨跌家数、涨跌幅榜都会偏
        out["warning"] = (f"全市场快照不完整：源报 {info['total']} 只，"
                          f"实取 {info['fetched']} 只（缺 {info['missing']} 只），"
                          "情绪与榜单可能有偏差")
    return out


@app.get("/api/indices")
def indices():
    try:
        return {"rows": sources.fetch_indices(), "error": None}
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
    """按代码/名称在全市场快照里搜；**6 位纯代码先走直查**。

    为什么要有直查：快照只含 A 股，ETF/LOF（510300、159915）和北交所新代码
    不在里面，只靠快照搜会把"平台主打选基"变成搜不到基金。
    直查命中就置顶，命中不了（代码不存在）再退回快照名称匹配。
    """
    t = q.strip().lower()
    if not t:
        return {"query": q, "total": 0, "rows": [], "exact": None}

    exact = None
    if re.fullmatch(r"(sh|sz|bj)?\d{6}", t):
        try:
            code, market = sources.parse_symbol(t)
            qt = sources.fetch_quote(code, market)
            exact = {"code": qt.get("code"), "name": qt.get("name"),
                     "price": qt.get("price"), "change_pct": qt.get("change_pct"),
                     "change": qt.get("change"), "amount": qt.get("amount"),
                     "turnover": qt.get("turnover"), "pe": qt.get("pe"),
                     "market_cap": qt.get("market_cap"), "industry": qt.get("industry"),
                     "_market": market}
        except (ValueError, SourceError):
            exact = None   # 代码不合法或该代码不存在 —— 回退到名称搜索，不报错

    raw = t[2:] if t[:2] in ("sh", "sz", "bj") else t
    rows = sources.fetch_all_a_shares()
    hits = [
        r for r in rows
        if raw in str(r.get("code") or "") or raw in str(r.get("name") or "").lower()
    ]
    if exact:
        hits = [r for r in hits if str(r.get("code")) != str(exact["code"])]
    hits.sort(key=lambda r: (
        0 if str(r.get("code") or "").startswith(raw) else 1,
        0 if str(r.get("name") or "").lower().startswith(raw) else 1,
        str(r.get("code") or ""),
    ))
    out = ([exact] if exact else []) + hits
    return {"query": q, "total": len(out), "rows": out[:limit],
            "exact": exact.get("code") if exact else None,
            "snapshot": sources.snapshot_info()}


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
def funds(limit: int = Query(20, ge=1, le=200)):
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

    bars = [
        Bar(date=r[0], open=r[1] or 0.0, close=r[2] or 0.0, high=r[3] or 0.0,
            low=r[4] or 0.0, volume=r[5])
        for r in rows if r[2] is not None
    ]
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
        return {"symbol": code, "points": sources.fetch_minute(code, market)}
    except SourceError as e:
        raise HTTPException(502, str(e)) from None


# ============================ 选股 ============================

@app.get("/api/strategies")
def strategies():
    """策略库元信息（名称/说明/默认参数），供前端动态渲染参数表单。"""
    return {"rows": [
        {"key": k, "name": v["name"], "desc": v["desc"],
         "params": v.get("params") or {}}
        for k, v in STRATEGIES.items()
    ]}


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


def _benchmark(bars: list[Bar]) -> dict:
    """同区间买入并持有 —— 回测不跟基准比就没有意义。"""
    close = [b.close for b in bars if b.close]
    if len(close) < 2 or close[0] <= 0:
        return {"buy_hold_return": None, "buy_hold_max_dd": None}
    return {
        "buy_hold_return": round(close[-1] / close[0] - 1, 4),
        "buy_hold_max_dd": None if (x := ind.max_drawdown(close)) is None else round(x, 4),
    }


@app.post("/api/backtest")
def backtest(req: BacktestReq):
    code, market = _sym(req.symbol)
    if req.strategy not in STRATEGIES:
        raise HTTPException(400, f"未知策略: {req.strategy}；可用: {list(STRATEGIES)}")

    try:
        s = _kline_series(code, market, want=max(req.bars, 500))
    except SourceError as e:
        raise HTTPException(502, f"日K取不到：{e}") from None

    bars = [
        Bar(date=r[0], open=r[1] or 0.0, close=r[2] or 0.0, high=r[3] or 0.0,
            low=r[4] or 0.0, volume=r[5])
        for r in s["rows"] if r[2] is not None
    ][-req.bars:]
    if len(bars) < 60:
        raise HTTPException(400, f"数据不足：{len(bars)} 根，至少 60 根")

    try:
        fn = build(req.strategy, req.params)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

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


@app.get("/api/backtest/runs")
def backtest_runs(limit: int = Query(20, ge=1, le=100)):
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT id, code, strategy, stats_json, oos_json, created_at, warnings "
            "FROM backtest_runs ORDER BY id DESC LIMIT ?", [limit]
        ).fetchall()
    finally:
        conn.close()
    return {"rows": [
        {"id": r[0], "code": r[1], "strategy": r[2],
         "stats": json.loads(r[3]) if r[3] else None,
         "oos_stats": json.loads(r[4]) if r[4] else None,
         "created_at": r[5], "warnings": r[6]}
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


@app.get("/api/watchlist")
def watchlist_get():
    conn = connect()
    try:
        recs = conn.execute(
            "SELECT code, name, note, added_at, group_name FROM watchlist "
            "ORDER BY added_at"
        ).fetchall()
    finally:
        conn.close()
    codes = [r[0] for r in recs]
    quotes: dict[str, dict] = {}
    quote_error = None
    missing: list[str] = []
    if codes:
        try:
            q = sources.fetch_quotes(codes)
            quotes = {r["code"]: r for r in q["rows"]}
            missing = q["missing"]
        except SourceError as e:
            quote_error = str(e)
    rows = []
    for r in recs:
        q = quotes.get(r[0]) or {}
        rows.append({
            "code": r[0], "name": r[1] or q.get("name"), "note": r[2],
            "added_at": r[3], "group_name": r[4],
            "price": q.get("price"), "change_pct": q.get("change_pct"),
            "change": q.get("change"), "turnover": q.get("turnover"),
            "volume_ratio": q.get("volume_ratio"), "pe": q.get("pe"),
            "amount": q.get("amount"), "main_inflow": q.get("main_inflow"),
            "quoted": bool(q),
        })
    return {"rows": rows, "quote_error": quote_error, "missing": missing,
            "as_of": _now_bj()}


@app.post("/api/watchlist")
def watchlist_add(req: WatchAdd):
    code, market = _sym(req.code)
    name = None
    try:
        name = sources.fetch_quote(code, market).get("name")
    except SourceError:
        pass  # 名称取不到就留空，不阻断入库（代码本身已校验）
    conn = connect()
    try:
        exists = conn.execute(
            "SELECT count(*) FROM watchlist WHERE code=?", [code]).fetchone()[0]
        if exists:
            return {"ok": True, "code": code, "already": True}
        conn.execute(
            "INSERT INTO watchlist (code, name, note, added_at, group_name)"
            " VALUES (?,?,?,?,?)",
            [code, name, req.note, _now_bj(), req.group_name],
        )
    finally:
        conn.close()
    return {"ok": True, "code": code, "name": name, "already": False}


@app.delete("/api/watchlist/{code}")
def watchlist_del(code: str):
    c, _ = _sym(code)
    conn = connect()
    try:
        n = conn.execute("DELETE FROM watchlist WHERE code=?", [c]).rowcount
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, f"自选池里没有 {c}")
    return {"ok": True, "code": c, "deleted": n}
