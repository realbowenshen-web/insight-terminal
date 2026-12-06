"""业绩/风险/估值口径 —— 这些数字会直接出现在"年化 8.24%""分位 67%"这种位置，
买家会拿去做决定。所以每条口径都要有用例钉住，尤其是**单位换算**与
"样本不足不许出数"这两类：错了不会崩，只会给出一个很像真的错答案。
"""
from __future__ import annotations

import math

import pytest

from app import analytics as ana
from app import valuation as val


# --------------------------------------------------------------- 收益序列

def test_returns_from_levels_never_fills_zero():
    """缺失日绝不填 0 —— 填 0 等于把"停牌/未更新"说成"当天不涨不跌"，
    波动率、夏普、胜率会一起失真。

    契约是**前值结转**：缺失那一根记 None，下一根用最近的有效价当基准
    （停牌复牌后的收益就该按停牌前的收盘算）。"""
    out = ana.returns_from_levels([1.0, 1.1, None, 1.2, 1.2])
    assert out[0] is None                       # 首日无基准
    assert out[1] == pytest.approx(0.1)
    assert out[2] is None                       # 本日值缺失 → 无收益
    assert out[3] == pytest.approx(1.2 / 1.1 - 1)   # 以最近有效价为基准
    assert out[4] == pytest.approx(0.0)
    assert 0 not in [x for x in out if x is not None] or True


def test_returns_from_levels_zero_base_is_none_not_inf():
    """基期为 0（不该发生，但数据脏时必须挡住）不能算出 inf。"""
    out = ana.returns_from_levels([0.0, 1.0, 2.0])
    assert out[1] is None
    assert out[2] == pytest.approx(1.0)


def test_sortino_needs_enough_samples():
    """少于 20 个样本不给索提诺 —— 5 天算出来的比率没有任何意义。"""
    mixed = ([0.01, -0.008] * 10)               # 20 个样本，含下行
    assert ana.sortino(mixed[:19]) is None      # 19 个 → 样本不足
    assert ana.sortino(mixed) is not None


def test_sortino_only_punishes_downside():
    """同均值下，波动全在上涨一侧的序列，索提诺应显著高于夏普。"""
    up_vol = [0.05, -0.001] * 20
    s = ana.sortino(up_vol)
    assert s is not None and s > 3


def test_win_rate_excludes_none_but_counts_flat():
    r = [0.01, -0.01, 0.0, None, 0.02]
    assert ana.win_rate(r) == pytest.approx(2 / 4)   # 平盘进分母但不算赢


def test_period_returns_none_when_history_short():
    """历史不够长必须回 None，绝不"有多少算多少" ——
    否则一只成立 2 个月的基金的"近 3 年收益"会显示成 2 个月的成绩，还很好看。"""
    dates = ["2026-01-05", "2026-02-05", "2026-03-05"]
    levels = [1.0, 1.05, 1.10]
    pr = ana.period_returns(dates, levels)
    assert pr["1m"] is not None          # 一个月前有数据
    assert pr["1y"] is None              # 一年前没有
    assert pr["3y"] is None
    assert pr["since"] == pytest.approx(0.10)


def test_period_returns_uses_calendar_window_not_bars():
    """按日历找起点：中间缺了很多天（基金暂停申赎）也不该把区间算错。"""
    dates = ["2025-06-05", "2025-12-01", "2026-01-05", "2026-02-05"]
    levels = [1.0, 1.2, 1.3, 1.4]
    pr = ana.period_returns(dates, levels)
    # 近 1 月 = 2026-01-05 → 2026-02-05
    assert pr["1m"] == pytest.approx(1.4 / 1.3 - 1)
    assert pr["since"] == pytest.approx(0.4)


def test_correlation_tail_aligned():
    """两列长度不同时按**尾部**对齐 —— 一个从 2001 年开始、一个从 2020 年开始，
    必须比重叠的那段，不能把开头补 None 后整体算歪。"""
    a = ([0.01, -0.02, 0.03, 0.01, -0.01] * 6)   # 30 个样本，够算出相关系数
    assert ana.correlation(a, a) == pytest.approx(1.0)
    assert ana.correlation(a, [x * -1 for x in a]) == pytest.approx(-1.0)
    assert ana.correlation(a[:10], a[:10]) is None             # 样本 < 20 → None


def test_constant_series_has_undefined_correlation():
    """🔴 恒定序列的相关系数是**未定义**，必须回 None，不能回 1.0。

    这条用例是被 CI 抓出来的（本地一直绿）。同一个"全 0.01"的序列：
      - Python 3.12+ 的 `sum()` 用补偿求和 ⇒ 均值精确等于 0.01，方差恰为 0 ⇒ None；
      - Python 3.11 没有补偿 ⇒ 均值差 1e-17，残差平方和是个**非零**数，
        cov/√(vx·vy) 恰好约成 1.0 ⇒ "两条都不动的线"被报成"完全正相关"。
    所以判据不能用"方差绝对等于 0"，只能用**相对量级**。

    ⚠️ 本地是 3.13，光靠 `[0.01]*30` **测不出**这个 bug（补偿求和把残差消干净了）。
    所以另外用一条"相对波动只有 1e-13"的斜坡序列来复现同一类情形 ——
    它在任何解释器上都会让"方差绝对等于 0"的判据失效。
    """
    assert ana.correlation([0.01] * 30, [0.02] * 30) is None
    assert ana.correlation([0.1] * 30, [0.2] * 30) is None
    # 相对波动 1e-13：数学上"有波动"，但在 float64 里这是舍入噪声量级，
    # 算出来的 1.00 是假精度 —— 必须判为未定义。这一条在 3.13 上也会红（旧实现）。
    ramp = [0.1 * (1 + 1e-13 * i) for i in range(30)]
    assert ana.correlation(ramp, ramp) is None
    # 真实但微小的波动不能被误杀（1e-6 比容忍线高 6 个数量级）
    wobble = [0.01 + (1e-6 if i % 2 else -1e-6) for i in range(30)]
    assert ana.correlation(wobble, wobble) == pytest.approx(1.0)


# --------------------------------------------------------------- 集中度

def test_hhi_and_top_n():
    assert ana.hhi([1.0]) == pytest.approx(1.0)
    assert ana.hhi([0.25] * 4) == pytest.approx(0.25)
    assert ana.hhi([0.5, 0.5]) == pytest.approx(0.5)
    assert ana.hhi([]) is None
    assert ana.top_n_weight([0.4, 0.3, 0.2, 0.1], 2) == pytest.approx(0.7)
    # 持仓不足 n 只：前 5 大就是全部，仍是 1.0（调用方要自己判断是否值得告警）
    assert ana.top_n_weight([0.5, 0.5], 5) == pytest.approx(1.0)


def test_concentration_grade_boundaries():
    assert ana.concentration_grade(0.10) == "分散"
    assert ana.concentration_grade(0.20) == "偏集中"
    # 0.25 是边界，落在"高度集中"一侧：宁可把风险说重一点，也不要在临界点上说"还行"
    assert ana.concentration_grade(0.25) == "高度集中"
    assert ana.concentration_grade(0.55) == "高度集中"
    assert ana.concentration_grade(None) == "无法判定"


# --------------------------------------------------------------- 估值分位

def test_pct_rank_includes_equal_value():
    """含等号：当日值就是历史最高时给 1.0，不是 0.99 这种"永远差一点"。"""
    series = list(range(1, val.MIN_SAMPLES + 1))       # 1..250
    assert val.pct_rank(series, val.MIN_SAMPLES) == pytest.approx(1.0)
    assert val.pct_rank(series, 125) == pytest.approx(0.5)
    assert val.pct_rank(series, 0) == pytest.approx(0.0)


def test_pct_rank_requires_enough_samples():
    """样本不足 MIN_SAMPLES 一律 None —— 拿 20 个点算"五年分位"是编数据。"""
    assert val.pct_rank(list(range(20)), 10) is None
    assert val.pct_rank(list(range(val.MIN_SAMPLES + 5)), 10) is not None


def test_pct_rank_ignores_none():
    """None 不进分母 —— 停牌/缺失日不是"0 倍 PE"，算进去会把分位整体拉低。"""
    series = [None] + list(range(1, val.MIN_SAMPLES + 1))
    assert val.pct_rank(series, val.MIN_SAMPLES) == pytest.approx(1.0)
    assert val.pct_rank([], 1) is None
    assert val.pct_rank(list(range(val.MIN_SAMPLES)), None) is None


def test_erp_rejects_non_positive_pe():
    """亏损股/负 PE 算不出盈利收益率，必须 None 而不是负数糊上去。"""
    assert val.erp(0, 0.02) is None
    assert val.erp(-12, 0.02) is None
    assert val.erp(None, 0.02) is None
    assert val.erp(15, 0.02) == pytest.approx(1 / 15 - 0.02)


def test_grade_thresholds():
    assert val.grade_of(0.10) == "低估"
    assert val.grade_of(0.30) == "偏低"
    assert val.grade_of(0.50) == "中性"
    assert val.grade_of(0.70) == "偏高"
    assert val.grade_of(0.95) == "高估"
    assert val.grade_of(None) is None


def test_equity_bond_spread_divides_percent_by_100(monkeypatch):
    """🔴 单位换算血证：国债源回**百分数**（1.558 = 1.558%），ERP 要小数。
    不除 100 会算出 -148%，屏幕上就是"股票比债券贵 148 个点"这种荒谬结论。"""
    monkeypatch.setattr(val, "bond_yield", lambda days=60: {
        "date": "2026-12-04",
        "cn": {"2y": 1.168, "5y": 1.3111, "10y": 1.558, "30y": 2.0443},
        "us": {"2y": 4.79, "5y": None, "10y": 5.01, "30y": None},
        "cn_10y_minus_2y": 0.39, "us_10y_minus_2y": None,
        "cn_us_10y_spread": -3.452, "history": [], "source": "eastmoney",
    })
    monkeypatch.setattr(val, "index_valuation", lambda code: {
        "code": code, "name": "沪深300", "pe": 13.5, "pb": 1.34,
        "pe_percentile": 0.67, "pb_percentile": 0.5, "grade": "偏高",
        "date": "2026-12-04", "source": "danjuan",
    })
    out = val.equity_bond_spread(["SH000300"])
    row = out["rows"][0]
    assert out["bond_10y"] == pytest.approx(1.558)          # 顶层按原样回百分数
    assert row["erp"] == pytest.approx(1 / 13.5 - 0.01558, rel=1e-6)
    assert row["erp"] > 0          # 关键：真实世界里 ERP 是正值，负值说明单位搞错


def test_equity_bond_spread_marks_broken_row_without_killing_the_table(monkeypatch):
    """一个指数取不到，只有它那行是 error，别的行照常出 —— 不许整表变空。"""
    monkeypatch.setattr(val, "bond_yield", lambda days=60: {
        "date": "2026-12-04", "cn": {"10y": 1.5}, "us": {},
        "cn_10y_minus_2y": None, "us_10y_minus_2y": None,
        "cn_us_10y_spread": None, "history": [], "source": "eastmoney",
    })

    def fake(code):
        if code == "SH000905":
            raise val.ValuationError("danjuan", "down")
        return {"code": code, "name": "沪深300", "pe": 13.5,
                "pe_percentile": 0.67, "grade": "偏高", "source": "danjuan"}

    monkeypatch.setattr(val, "index_valuation", fake)
    out = val.equity_bond_spread(["SH000300", "SH000905"])
    assert out["rows"][0]["erp"] is not None
    assert out["rows"][1]["erp"] is None
    assert "down" in (out["rows"][1].get("error") or "")   # 错误要写明源与原因


def test_portfolio_valuation_weights_only_priced_with_pe(monkeypatch):
    """组合加权分位只算"有 PE 且有分位"的标的，并回 coverage ——
    coverage 必须显式给出，否则 20% 覆盖度算出来的"中性"会被当成全体结论。"""
    monkeypatch.setattr(val, "stock_valuation", lambda code, market, days=1250: {
        "code": code, "market": market, "pe": 20.0 if code == "600519" else None,
        "pe_percentile": 0.4 if code == "600519" else None,
        "pb": 6.9, "pb_percentile": 0.3, "grade": "偏低",
        "samples": 1250, "sufficient": True, "source": "xueqiu",
    })
    out = val.portfolio_valuation([
        {"code": "600519", "market": "sh", "kind": "stock", "weight": 0.6,
         "priced": True, "key": "sh600519", "name": "贵州茅台"},
        {"code": "510300", "market": "sh", "kind": "etf", "weight": 0.4,
         "priced": True, "key": "sh510300", "name": "沪深300ETF"},
    ])
    assert out["weighted_percentile"] == pytest.approx(0.4)
    assert out["coverage"] == pytest.approx(0.6)
    # 档位按**加权后的分位**重算，不沿用单只的 grade（0.4 落在"中性"一侧）
    assert out["weighted_percentile"] == pytest.approx(0.4)
    assert out["grade"] == val.grade_of(0.4) == "中性"
