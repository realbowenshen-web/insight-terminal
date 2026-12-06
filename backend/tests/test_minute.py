"""分时取数的守卫：三家报文形状 + 兜底链 + 单位对齐。

守的是三类"不崩但会用错数据"的洞：

1. **单源即空白**：东财 `push2` 被拒时，个股页分时整块空白，而同一时刻
   腾讯/新浪都还活着。没有兜底链，一次源故障就等于功能缺失。
2. **累计量当增量**：腾讯分时第三列是**累计**成交量。直接上屏会让量柱
   一路单调变高，看起来像"尾盘放天量"，用户据此判"放量突破"就是错的。
3. **单位不齐**：东财/腾讯给手、新浪给股。同一张图里混着两种单位，
   兜底切源时量柱高度会突然差 100 倍。

三家实测首行必须一致（600519 09:30：价 1489.88、量 726 手、均价 1489.88），
所以下面的夹具直接照真实报文写。
"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

from app import sources  # noqa: E402
from app.sources import SourceError  # noqa: E402


class _Resp:
    def __init__(self, data, status: int = 200, text: str | None = None):
        self._data = data
        self.status_code = status
        self.text = text

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


def _patch(monkeypatch, payload):
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _Resp(payload))


# ---------------------------------------------------------------- 东财

def test_minute_eastmoney_parses_avg_and_day(monkeypatch):
    """`f58` 是均价，`f51` 前 10 位是交易日 —— 两个都得取到。"""
    _patch(monkeypatch, {"data": {"trends": [
        "2026-12-04 09:30,1489.88,726,1489.88",
        "2026-12-04 09:31,1477.07,814,1487.14",
    ]}})
    rows = sources._minute_eastmoney("600519", "sh")
    assert [r["time"] for r in rows] == ["09:30", "09:31"]
    assert rows[0]["date"] == "2026-12-04"
    assert rows[0]["price"] == pytest.approx(1489.88)
    assert rows[0]["volume"] == pytest.approx(726.0)
    assert rows[1]["avg"] == pytest.approx(1487.14)


def test_minute_eastmoney_skips_short_rows(monkeypatch):
    """解析不了的行跳过，不许用 IndexError 把整块拖崩。"""
    _patch(monkeypatch, {"data": {"trends": ["bad", "2026-12-04 09:30,1489.88,726"]}})
    rows = sources._minute_eastmoney("600519", "sh")
    assert len(rows) == 1


# ---------------------------------------------------------------- 腾讯

def test_minute_tencent_volume_is_incremental(monkeypatch):
    """第三列是**累计**量，必须差分成每分钟增量。

    守卫要点：改成直接取 `p[2]` 当量，本用例立刻报红（末尾会变成 1540）。
    """
    _patch(monkeypatch, {"code": 0, "data": {"sh600519": {"data": {
        "date": "20261204",
        "data": ["0930 1489.88 726 108165288.00",
                 "0931 1477.07 1540 228388155.00"],
    }}}})
    rows = sources._minute_tencent("600519", "sh")
    assert [r["time"] for r in rows] == ["09:30", "09:31"]
    assert rows[0]["volume"] == pytest.approx(726.0)
    assert rows[1]["volume"] == pytest.approx(814.0)      # 1540 - 726
    assert rows[0]["date"] == "2026-12-04"


def test_minute_tencent_avg_from_cumulative_amount(monkeypatch):
    """均价 = 累计成交额 / 累计成交股数（手 × 100）。"""
    _patch(monkeypatch, {"data": {"sh600519": {"data": {"date": "20261204", "data": [
        "0930 1489.88 726 108165288.00",
    ]}}}})
    rows = sources._minute_tencent("600519", "sh")
    assert rows[0]["avg"] == pytest.approx(1489.88, abs=0.01)


def test_minute_tencent_missing_date_is_none(monkeypatch):
    """源没给交易日就是 None，不许拿今天硬填。"""
    _patch(monkeypatch, {"data": {"sh600519": {"data": {"data": [
        "0930 1489.88 726 108165288.00",
    ]}}}})
    rows = sources._minute_tencent("600519", "sh")
    assert rows[0]["date"] is None


# ---------------------------------------------------------------- 新浪

def test_minute_sina_shares_converted_to_lots(monkeypatch):
    """新浪 `v` 是**股**，统一折成手（÷100）与另两家对齐。"""
    _patch(monkeypatch, {"result": {"data": [
        {"m": "09:30:00", "v": "72600", "p": "1489.88",
         "avg_p": "1489.88", "tot_v": "72600"},
    ]}})
    rows = sources._minute_sina("600519", "sh")
    assert rows[0]["time"] == "09:30"
    assert rows[0]["volume"] == pytest.approx(726.0)
    assert rows[0]["avg"] == pytest.approx(1489.88)
    assert rows[0]["date"] is None


# ---------------------------------------------------------------- 兜底链

def _stub(monkeypatch, *, ok: set[str]):
    called: list[str] = []

    def mk(name):
        def f(code, market):
            called.append(name)
            if name not in ok:
                raise SourceError(name, "down")
            return [{"date": "2026-12-04", "time": "09:30", "price": 1.0,
                     "volume": 1.0, "avg": 1.0}]
        return f

    monkeypatch.setattr(sources, "_minute_eastmoney", mk("eastmoney"))
    monkeypatch.setattr(sources, "_minute_tencent", mk("tencent"))
    monkeypatch.setattr(sources, "_minute_sina", mk("sina"))
    return called


def test_minute_fallback_order(monkeypatch):
    """三家全挂时错误里必须按 东财→腾讯→新浪 逐个留痕。"""
    called = _stub(monkeypatch, ok=set())
    with pytest.raises(SourceError) as ei:
        sources.fetch_minute("600519", "sh")
    assert called == ["eastmoney", "tencent", "sina"]
    msg = str(ei.value)
    for name in ("eastmoney", "tencent", "sina"):
        assert f"[{name}]" in msg


def test_minute_prefers_eastmoney(monkeypatch):
    called = _stub(monkeypatch, ok={"eastmoney", "tencent", "sina"})
    _, src = sources.fetch_minute("600519", "sh")
    assert src == "eastmoney"
    assert called == ["eastmoney"]        # 后面两家不该被调用


def test_minute_reaches_sina_when_first_two_down(monkeypatch):
    _stub(monkeypatch, ok={"sina"})
    rows, src = sources.fetch_minute("600519", "sh")
    assert src == "sina"
    assert len(rows) == 1


def test_minute_empty_result_falls_through(monkeypatch):
    """返回空列表也算这次没取到，必须继续兜底 —— 空不等于"这只票没有分时"。"""
    def empty(code, market):
        return []

    good = [{"date": "2026-12-04", "time": "09:30", "price": 1.0,
             "volume": 1.0, "avg": 1.0}]
    monkeypatch.setattr(sources, "_minute_eastmoney", empty)
    monkeypatch.setattr(sources, "_minute_tencent", empty)
    monkeypatch.setattr(sources, "_minute_sina", lambda c, m: good)
    rows, src = sources.fetch_minute("600519", "sh")
    assert src == "sina" and rows == good
