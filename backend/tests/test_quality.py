"""财报异常信号：判据的边界比判据本身重要。

这里刻意只测纯函数 `analyze_periods`：它不碰网络，阈值与口径的变化会立刻
在这一层显形。凡是「拿上一季当去年同期」「小数上放大 8 倍」「缺失当成正常」
这三类错误，都能在这里钉住。
"""
import pytest

from app import quality


def _p(period: str, **kw):
    base = {
        "period": period, "period_label": period[:4] + "三季报",
        "ocf_to_profit": 1.2, "ocf_to_profit_basis": "源口径",
        "sales_cash_to_revenue": 1.0, "profit_quality": 0.95,
        "gross_margin_pct": 40.0, "revenue_yoy_pct": 10.0,
        "net_profit_yoy_pct": 8.0, "receivable_days": 40.0,
        "inventory_days": 100.0, "debt_ratio_pct": 40.0,
    }
    base.update(kw)
    return base


def by_key(out):
    return {f["key"]: f for f in out["flags"]}


def test_cash_poor_profit_is_red():
    out = quality.analyze_periods([_p("2026-09-30", ocf_to_profit=0.12),
                                  _p("2025-09-30")])
    assert by_key(out)["ocf"]["level"] == "red"
    assert out["counts"]["red"] == 1


def test_year_ago_must_be_same_period_not_previous_quarter():
    """🔴 只有 Q2 与 Q3 两期时，毛利率同比必须判「不适用」。

    拿上一季比是环比，季节性会把它彻底带偏（Q3 与 Q2 的毛利率本来不同）。
    """
    out = quality.analyze_periods([_p("2026-09-30", gross_margin_pct=30.0),
                                  _p("2026-06-30", gross_margin_pct=45.0)])
    assert by_key(out)["gross"]["level"] == "na"
    assert out["year_ago_period"] is None


def test_days_ratio_on_tiny_base_is_not_a_signal():
    """0.4 天 vs 0.05 天 = 8 倍，但这是分母太小，不是放宽信用。

    不设下限门槛，这条判据会在白酒/零售这类现款现货的公司上常年误报。
    """
    out = quality.analyze_periods([_p("2026-09-30", receivable_days=0.4),
                                  _p("2025-09-30", receivable_days=0.05)])
    flag = by_key(out)["receivable"]
    assert flag["level"] == "ok"
    assert "不具参考意义" in flag["text"]


def test_days_jump_with_growing_revenue_is_amber():
    out = quality.analyze_periods([_p("2026-09-30", receivable_days=90.0),
                                  _p("2025-09-30", receivable_days=50.0)])
    flag = by_key(out)["receivable"]
    assert flag["level"] == "amber"    # 1.8 倍未到 2 倍红线
    assert "营收仍在增长" in flag["text"]


def test_same_days_jump_with_shrinking_revenue_is_not_a_flag():
    """营收下滑时周转天数变长是生意变差，不是造假信号 —— 两件事不同判据。"""
    out = quality.analyze_periods([_p("2026-09-30", receivable_days=90.0,
                                      revenue_yoy_pct=-12.0),
                                  _p("2025-09-30", receivable_days=50.0)])
    assert by_key(out)["receivable"]["level"] == "ok"


def test_financial_industry_skips_cash_and_debt_rules():
    """银行/保险没有毛利率，也没有工商口径的经营现金流。硬套阈值 = 永久红旗。"""
    out = quality.analyze_periods([_p("2026-09-30", gross_margin_pct=None,
                                      debt_ratio_pct=92.0),
                                  _p("2025-09-30", gross_margin_pct=None)])
    k = by_key(out)
    assert k["ocf"]["level"] == "na" and k["debt"]["level"] == "na"
    assert k["debt"]["level"] != "red"


def test_degraded_source_yields_na_not_ok():
    """降级口径（业绩报表端点）没有扣非/收现/周转天数：必须 na。

    补 0 会让「销售收现/营收 = 0」变成一条假红旗；补默认值会变成假绿。
    """
    out = quality.analyze_periods([_p("2026-09-30", ocf_to_profit=None,
                                      sales_cash_to_revenue=None,
                                      profit_quality=None, receivable_days=None,
                                      inventory_days=None, debt_ratio_pct=None)])
    k = by_key(out)
    for key in ("ocf", "cash_rev", "profit_quality", "receivable",
                "inventory", "debt"):
        assert k[key]["level"] == "na", key


def test_revenue_up_profit_down_is_flagged():
    out = quality.analyze_periods([_p("2026-09-30", revenue_yoy_pct=18.0,
                                      net_profit_yoy_pct=-35.0),
                                  _p("2025-09-30")])
    assert by_key(out)["divergence"]["level"] == "red"


def test_summary_names_the_flags():
    out = quality.analyze_periods([_p("2026-09-30", ocf_to_profit=0.2,
                                      profit_quality=0.4),
                                  _p("2025-09-30")])
    assert "利润含金量" in out["summary"] and "利润构成" in out["summary"]
    assert out["counts"]["red"] == 2
    assert out["score"] == 4


def test_non_stock_is_not_applicable():
    """指数/基金没有财报：给 applicable=False，不是空信号列表。"""
    out = quality.analyze("510300", "sh")
    assert out["applicable"] is False and out["flags"] == []
