"""P1 冒烟：迁移、解析层（罐头报文，不打真网）、upsert 幂等、health。
真实取数走手工验收（refresh=1 拉真源），不进 CI 防抖动。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 必须在 import app 前指到临时数据目录
_tmp = tempfile.mkdtemp(prefix="insight-test-")
os.environ["INSIGHT_DATA_DIR"] = _tmp

from app.db import connect, db_path, migrate  # noqa: E402
from app.sources import KlineRow, SourceError, fetch_tencent, parse_symbol  # noqa: E402
from app.main import app  # noqa: E402


def test_migrate_creates_tables_and_is_idempotent():
    conn = connect()
    try:
        assert migrate(conn) == [1]
        assert migrate(conn) == []  # 幂等
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info('kline_daily')").fetchall()}
        assert {"symbol", "date", "open", "close", "source", "fqt"} <= cols
    finally:
        conn.close()
    assert db_path().exists()


def test_parse_symbol():
    assert parse_symbol("600519") == ("600519", "sh")
    assert parse_symbol("sh600519") == ("600519", "sh")
    assert parse_symbol("000001") == ("000001", "sz")
    assert parse_symbol("300750") == ("300750", "sz")
    with pytest.raises(ValueError):
        parse_symbol("abc")
    with pytest.raises(ValueError):
        parse_symbol("12345")  # 5 位不猜


def test_num_none_not_zero():
    from app.sources import _num
    assert _num("") is None
    assert _num("-") is None
    assert _num(None) is None
    assert _num("12.3") == 12.3


def test_parse_tencent_canned():
    canned = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-12-04", "1500.00", "1520.50", "1525.00", "1495.00", "32000", ""],
                    ["2026-12-03", "1490.00", "1500.00", "1510.00", "1480.00", "28000", ""],
                ]
            }
        },
    }
    rows = _parse_tx(canned, "600519", "sh")
    assert len(rows) == 2
    assert rows[0].date == "2026-12-04"
    assert rows[0].close == 1520.5
    assert rows[0].amount is None  # 空串 -> None，不补 0


def _parse_tx(data, code, market):
    """绕过网络：直接复用 fetch_tencent 的解析逻辑做单测的辅助（罐头注入）。"""
    import app.sources as s

    orig_get = s.requests.get
    class _FakeResp:
        status_code = 200
        def json(self):
            return data
    s.requests.get = lambda *a, **k: _FakeResp()
    try:
        return s.fetch_tencent(code, market)
    finally:
        s.requests.get = orig_get


def test_source_error_on_waf_page():
    import app.sources as s

    class _FakeResp:
        status_code = 200
        text = "<html>请完成验证</html>"
        def json(self):
            raise ValueError("not json")
    orig = s.requests.get
    s.requests.get = lambda *a, **k: _FakeResp()
    try:
        with pytest.raises(SourceError) as ei:
            s.fetch_eastmoney("600519", "sh")
        assert "拦截页" in str(ei.value) or "非 JSON" in str(ei.value)
    finally:
        s.requests.get = orig


def test_upsert_idempotent():
    conn = connect()
    try:
        row = KlineRow("2026-12-04", 1.0, 2.0, 3.0, 0.5, None, None)
        for _ in range(2):
            conn.execute(
                "INSERT OR REPLACE INTO kline_daily VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?)",
                ["600519", row.date, row.open, row.close, row.high, row.low,
                 row.volume, row.amount, "eastmoney", "qfq", "2026-12-04T22:00:00+08:00"],
            )
        n = conn.execute(
            "SELECT count(*) FROM kline_daily WHERE symbol='600519'").fetchone()[0]
        assert n == 1
        # volume NULL 入库后仍是 NULL，未被补 0
        v = conn.execute(
            "SELECT volume FROM kline_daily WHERE symbol='600519'").fetchone()[0]
        assert v is None
    finally:
        conn.close()


def test_health_and_bad_symbol():
    with TestClient(app) as c:
        h = c.get("/health").json()
        assert h["ok"] is True and h["version"]
        r = c.get("/api/kline/daily", params={"symbol": "xyz"})
        assert r.status_code == 400
