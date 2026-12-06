"""洞见终端 · 本机服务（FastAPI）。启动时跑迁移；数据落用户数据目录。"""
from __future__ import annotations

import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .db import connect, db_path, migrate
from .sources import SourceError, fetch_kline_daily, parse_symbol

VERSION = "0.1.3"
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


@app.get("/health")
def health():
    return {"ok": True, "version": VERSION, "db": str(db_path())}


@app.get("/api/kline/daily")
def get_kline_daily(
    symbol: str = Query(..., description="600519 / sh600519"),
    limit: int = Query(250, ge=1, le=1000),
    refresh: bool = False,
):
    """日K：库里新鲜（当日已取）直接读库，否则走 东财->腾讯 回退链入库后返回。

    截断可见：只回最近 limit 根，并在响应里写明 total 与截断与否。
    """
    try:
        code, market = parse_symbol(symbol)
    except ValueError as e:
        raise HTTPException(400, str(e))

    conn = connect()
    try:
        if not refresh:
            fresh = conn.execute(
                "SELECT count(*) FROM kline_daily WHERE symbol=? AND fetched_at >= ?",
                [code, _now_bj()[:10]],
            ).fetchone()[0]
            if fresh:
                return _read_db(conn, code, limit)
        try:
            rows, source = fetch_kline_daily(code, market)
        except SourceError as e:
            raise HTTPException(502, str(e))
        for r in rows:
            conn.execute(
                "INSERT OR REPLACE INTO kline_daily VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?)",
                [code, r.date, r.open, r.close, r.high, r.low,
                 r.volume, r.amount, source, "qfq", _now_bj()],
            )
        return _read_db(conn, code, limit, source=source, fetched=len(rows))
    finally:
        conn.close()


def _read_db(conn, code: str, limit: int, source: str | None = None,
             fetched: int | None = None):
    total = conn.execute(
        "SELECT count(*) FROM kline_daily WHERE symbol=? AND fqt='qfq'", [code]
    ).fetchone()[0]
    recs = conn.execute(
        "SELECT date, open, close, high, low, volume, amount, source "
        "FROM kline_daily WHERE symbol=? AND fqt='qfq' "
        "ORDER BY date DESC LIMIT ?", [code, limit],
    ).fetchall()
    return {
        "symbol": code,
        "total": total,
        "returned": len(recs),
        "truncated": total > len(recs),
        "source": source or (recs[0][7] if recs else None),
        "fetched": fetched,
        "rows": [
            {"date": r[0], "open": r[1], "close": r[2], "high": r[3],
             "low": r[4], "volume": r[5], "amount": r[6]}
            for r in recs
        ],
    }
