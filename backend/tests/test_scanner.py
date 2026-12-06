"""选股筛选的条件语义守卫。

踩过的坑：新浪兜底源不提供量比，旧实现把"量比缺失"当"不满足"，
于是用户设了量比≥1.5 就得到 **0 行**结果，而界面还说"条件已跳过" ——
把源缺陷说成了"今天没有符合条件的股票"。这两件事必须分开。
"""
from __future__ import annotations

from app.scanner import Filter


def row(code, name="甲", **kw):
    base = {"code": code, "name": name, "price": 10.0, "change_pct": 3.0,
            "turnover": 5.0, "amount": 2e8, "market_cap": 50e8,
            "volume_ratio": None, "main_inflow": None, "industry": None,
            "pe": 12.0, "pb": 1.5}
    base.update(kw)
    return base


def test_field_absent_market_wide_disables_condition():
    rows = [row("A"), row("B", "乙")]
    out, notes = Filter(min_volume_ratio=1.5).apply(rows)
    assert [r["code"] for r in out] == ["A", "B"], "条件不该生效，也不该把结果清零"
    assert any("未生效" in n and "量比" in n for n in notes), notes


def test_field_present_condition_takes_effect():
    rows = [row("A", volume_ratio=2.0), row("B", "乙", volume_ratio=1.0)]
    out, notes = Filter(min_volume_ratio=1.5).apply(rows)
    assert [r["code"] for r in out] == ["A"]
    assert notes == []


def test_partial_missing_is_conservative_and_reported():
    rows = [row("A", volume_ratio=2.0), row("B", "乙", volume_ratio=None)]
    out, notes = Filter(min_volume_ratio=1.5).apply(rows)
    assert [r["code"] for r in out] == ["A"], "个别缺失按不满足处理（保守）"
    assert any("缺失按不满足处理" in n for n in notes), notes


def test_industry_absent_market_wide_disables_condition():
    rows = [row("A"), row("B", "乙")]
    out, notes = Filter(industry="银行").apply(rows)
    assert [r["code"] for r in out] == ["A", "B"]
    assert any("行业条件本次未生效" in n for n in notes), notes


def test_industry_present_filters():
    rows = [row("A", industry="银行"), row("B", "乙", industry="半导体")]
    out, notes = Filter(industry="银行").apply(rows)
    assert [r["code"] for r in out] == ["A"]
    assert notes == []


def test_exclude_st_and_new():
    rows = [row("A"), row("B", "ST某某"), row("C", "N新股"), row("D", "退市股")]
    out, _ = Filter().apply(rows)
    assert [r["code"] for r in out] == ["A"]


def test_bounds_are_inclusive():
    rows = [row("A", price=5.0), row("B", "乙", price=5.01)]
    out, _ = Filter(min_price=5.0).apply(rows)
    assert [r["code"] for r in out] == ["A", "B"]


def test_scale_applied_for_cap_and_amount():
    # market_cap 以"亿元"为单位传入条件，行内是"元"
    rows = [row("A", market_cap=50e8), row("B", "乙", market_cap=500e8)]
    out, _ = Filter(max_market_cap=100).apply(rows)
    assert [r["code"] for r in out] == ["A"], "50 亿应命中，500 亿应被排除"
