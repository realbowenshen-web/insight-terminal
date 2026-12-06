"""六大指数取数的守卫：东财 → 腾讯，且腾讯的万元要折成元。

为什么必须有兜底：东财 `push2` / `push2his` 会同时段 RemoteDisconnected
（2026-12-06 实测）。只挂一家时总览页顶部的指数条直接变成 `indices: null`，
用户看到的是一个没有大盘的平台。

为什么必须折单位：腾讯 `p[37]` 是**万元**，东财 `f6` 是**元**。不折的话
成交额会小 10000 倍，界面上"两市成交 9341 万"看着像休市。
"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

from app import sources  # noqa: E402
from app.sources import SourceError  # noqa: E402


class _Resp:
    def __init__(self, data=None, text: str | None = None, status: int = 200):
        self._data = data
        self.text = text
        self.status_code = status
        self.content = (text or "").encode("gbk")

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


def _tencent_line(name: str, code: str, price: float, prev: float,
                  chg: float, pct: float, amount_wan: float) -> str:
    """拼一条腾讯指数行情。88 个字段只填被解析的那些，其余留空。"""
    p = [""] * 88
    p[1], p[2], p[3], p[4] = name, code, f"{price}", f"{prev}"
    p[31], p[32], p[37] = f"{chg}", f"{pct}", f"{amount_wan}"
    return f'v_sh{code}="' + "~".join(p) + '";'


def test_indices_tencent_parses_and_converts_amount(monkeypatch):
    line = _tencent_line("上证指数", "000001", 3618.69, 3664.02, -45.33, -1.24, 93416027)
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _Resp(text=line))
    rows = sources._indices_tencent()
    assert rows[0]["name"] == "上证指数"
    assert rows[0]["code"] == "000001"
    assert rows[0]["price"] == pytest.approx(3618.69)
    assert rows[0]["change"] == pytest.approx(-45.33)
    assert rows[0]["change_pct"] == pytest.approx(-1.24)
    # 万元 → 元
    assert rows[0]["amount"] == pytest.approx(93416027 * 1e4)


def test_indices_prefers_eastmoney(monkeypatch):
    called: list[str] = []

    def em():
        called.append("eastmoney")
        return [{"code": "000001", "name": "上证指数", "price": 1.0,
                 "change_pct": 0.0, "change": 0.0, "amount": None}]

    def tx():
        called.append("tencent")
        return [{"code": "000001", "name": "上证指数", "price": 2.0,
                 "change_pct": 0.0, "change": 0.0, "amount": None}]

    monkeypatch.setattr(sources, "_indices_eastmoney", em)
    monkeypatch.setattr(sources, "_indices_tencent", tx)
    rows, src = sources.fetch_indices()
    assert src == "eastmoney"
    assert called == ["eastmoney"]
    assert rows[0]["price"] == 1.0


def test_indices_falls_back_to_tencent(monkeypatch):
    def em():
        raise SourceError("eastmoney", "down")

    monkeypatch.setattr(sources, "_indices_eastmoney", em)
    monkeypatch.setattr(sources, "_indices_tencent",
                        lambda: [{"code": "000001", "name": "上证指数", "price": 2.0,
                                  "change_pct": 0.0, "change": 0.0, "amount": None}])
    rows, src = sources.fetch_indices()
    assert src == "tencent"
    assert rows[0]["price"] == 2.0


def test_indices_empty_eastmoney_falls_through(monkeypatch):
    """东财回空表也算没取到 —— 空不等于"今天没有指数"。"""
    monkeypatch.setattr(sources, "_indices_eastmoney", list)
    monkeypatch.setattr(sources, "_indices_tencent",
                        lambda: [{"code": "000001", "name": "上证指数", "price": 2.0,
                                  "change_pct": 0.0, "change": 0.0, "amount": None}])
    _, src = sources.fetch_indices()
    assert src == "tencent"
