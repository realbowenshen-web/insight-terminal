"""代码前缀解析 + 指标边界的守卫（纯内存，不打网）。

这两块都是"静默出错"高发区：
  - 前缀判错 ⇒ 拉到别的市场的行情，或者直接搜不到（血证：510300 报"无法推断市场"）；
  - 窗口不足返回 0 ⇒ 图上画出一条假的均线，用户会当真。
"""
from __future__ import annotations

import pytest

from app import indicators as ind
from app.sources import parse_symbol


@pytest.mark.parametrize("raw,expect", [
    ("600519", ("600519", "sh")),      # 沪主板
    ("688981", ("688981", "sh")),      # 科创板
    ("900901", ("900901", "sh")),      # 沪 B 股
    ("000001", ("000001", "sz")),      # 深主板
    ("300750", ("300750", "sz")),      # 创业板
    ("200596", ("200596", "sz")),      # 深 B 股
    ("510300", ("510300", "sh")),      # 沪 ETF
    ("588000", ("588000", "sh")),      # 科创 50 ETF
    ("159915", ("159915", "sz")),      # 深 ETF
    ("110059", ("110059", "sh")),      # 沪可转债
    ("113050", ("113050", "sh")),
    ("123456", ("123456", "sz")),      # 深可转债
    ("920000", ("920000", "bj")),      # 北交所新代码段（必须先于"9→沪"）
    ("430047", ("430047", "bj")),
    ("830799", ("830799", "bj")),
    ("sz000001", ("000001", "sz")),
    ("bj430047", ("430047", "bj")),
])
def test_parse_symbol_markets(raw, expect):
    assert parse_symbol(raw) == expect


def test_parse_symbol_rejects_garbage():
    for bad in ("abc", "12345", "1234567", ""):
        with pytest.raises(ValueError):
            parse_symbol(bad)


# ---------------- 指标：窗口不足必须是 None，不是 0 ----------------

def test_sma_insufficient_window_is_none():
    out = ind.sma([1.0, 2.0, 3.0], 5)
    assert out == [None, None, None], "窗口不足必须给 None，补 0 会画出一条假均线"
    assert ind.last_valid(out) is None


def test_sma_none_inside_window_propagates():
    out = ind.sma([1.0, None, 3.0, 4.0, 5.0], 3)
    # i=2 的窗口 [1, None, 3] 含缺失 ⇒ None；i=3 的窗口 [None,3,4] ⇒ None
    assert out[2] is None and out[3] is None
    assert out[4] == pytest.approx(4.0)   # [3,4,5]


def test_compute_all_short_series_has_no_fake_numbers():
    close = [10.0] * 30
    high = [10.5] * 30
    low = [9.5] * 30
    vol = [1000.0] * 30
    res = ind.compute_all(close, high, low, vol)
    # 30 根算不出 MA60/MA120/MA250 —— 整条必须为 None
    assert all(v is None for v in res["ma60"])
    assert all(v is None for v in res["ma250"])
    # 但 MA5 应当有值，且等于真实均值（不是 0）
    assert res["ma5"][-1] == pytest.approx(10.0)
    assert res["ma5"][:4] == [None] * 4


def test_max_drawdown_on_flat_equity_is_zero_not_none():
    assert ind.max_drawdown([100.0, 100.0, 100.0]) == pytest.approx(0.0)
    assert ind.max_drawdown([100.0, 80.0, 120.0]) == pytest.approx(-0.2)
    assert ind.max_drawdown([]) is None
