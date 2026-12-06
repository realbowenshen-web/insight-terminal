"""情绪温度（市场宽度）的确定性守卫。

为什么必须钉死：这一块算错不会报错，只会**给出一个看起来很专业的错数字**。
血证：首版只拉了 2000 只（东财分页上限）却按"全市场"算，
把冰点 14.1 报成"偏暖 64.0"，还配了"可以适度加仓"的建议 —— 方向完全相反。
"""
from __future__ import annotations

import pytest

from app.timing import breadth_from_rows


def rows(*items):
    return [{"code": c, "change_pct": p, "amount": a} for c, p, a in items]


def test_empty_snapshot_raises_not_fake_temperature():
    with pytest.raises(RuntimeError):
        breadth_from_rows([])


def test_all_null_pct_raises():
    with pytest.raises(RuntimeError):
        breadth_from_rows([{"code": "600519", "change_pct": None, "amount": 1.0}])


def test_breadth_counts_are_consistent():
    r = rows(("600519", 1.0, 1e8), ("000001", -1.0, 1e8), ("300750", 0.0, 1e8),
             ("510300", None, 1e7))   # 停牌/无有效报价
    b = breadth_from_rows(r)
    bb = b["breadth"]
    assert (bb["up"], bb["down"], bb["flat"]) == (1, 1, 1)
    assert bb["valid"] == 3, "无涨跌幅的标的不进分母"
    assert bb["up_ratio"] == pytest.approx(1 / 3, abs=1e-4), "up_ratio 由后端四舍五入到 4 位"
    assert b["total_amount"] == pytest.approx(3e8 + 1e7), "成交额含无涨跌幅标的"


def test_limit_up_threshold_by_board():
    """涨停判定用 9.5/19.5/29.0 的容差，不是 10/20/30。

    因为涨跌停价要按 0.01 元取整：1.05 元的股票涨停价 = 1.15（+9.52%），
    拿 10% 当阈值会把一堆低价股涨停漏掉。
    """
    r = rows(("600519", 10.0, 1.0),      # 主板涨停
             ("600520", 9.5, 1.0),       # 低价股取整后的涨停（+9.52%）
             ("600521", 9.4, 1.0),       # 差一口气，不算
             ("300750", 20.0, 1.0),      # 创业板涨停
             ("300751", 15.0, 1.0),      # 不算
             ("830799", 30.0, 1.0),      # 北交所涨停
             ("830798", 25.0, 1.0))      # 不算
    bb = breadth_from_rows(r)["breadth"]
    assert bb["limit_up"] == 4, "命中：主板 2 根 + 创业板 1 根 + 北交所 1 根"


def test_big_move_counts():
    r = rows(("A", 5.0, 1.0), ("B", 4.99, 1.0), ("C", -5.0, 1.0), ("D", -4.0, 1.0))
    bb = breadth_from_rows(r)["breadth"]
    assert bb["up_5pct"] == 1
    assert bb["down_5pct"] == 1


def test_temperature_bounds_and_direction():
    # 全涨 ⇒ 温度高；全跌 ⇒ 温度低。方向反了就等于给用户反向建议。
    up_all = breadth_from_rows(rows(("600519", 3.0, 1.0), ("000001", 2.0, 1.0)))
    dn_all = breadth_from_rows(rows(("600519", -3.0, 1.0), ("000001", -2.0, 1.0)))
    assert up_all["temperature"] > dn_all["temperature"]
    for b in (up_all, dn_all):
        assert 0 <= b["temperature"] <= 100
        assert b["state"] and b["advice"]
