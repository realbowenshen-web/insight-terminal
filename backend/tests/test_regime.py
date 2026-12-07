"""市场位置引擎的口径。

这里的每一个函数都会直接变成界面上的"分位 / 胜率 / 通道线"，
算错不会报错，只会让用户看到一张很自信的错图。
"""
from __future__ import annotations

import math

import pytest

from app import regime


def _series(vals: list[float], start: int = 0) -> list[tuple[str, float]]:
    from datetime import date
    d0 = date(2020, 1, 1)
    return [(date.fromordinal(d0.toordinal() + start + i).isoformat(), v)
            for i, v in enumerate(vals)]


# --------------------------------------------------------------- 分位

def test_percentile_counts_equal_as_below():
    """含等于：最大值分位必须是 1.0，不是 0.999…。
    用 `<` 会让"当前就是历史最高"显示成 99.x%，看起来差一点没到顶。"""
    xs = [float(i) for i in range(300)]
    assert regime._percentile(xs, 299.0) == 1.0
    assert regime._percentile(xs, 0.0) == pytest.approx(1 / 300, abs=1e-4)


def test_percentile_refuses_short_sample():
    """样本不足回 None —— 不能用两年的数据冒充"十年分位"。"""
    assert regime._percentile([1.0, 2.0, 3.0], 3.0) is None


def test_quantile_matches_linear_interpolation():
    xs = [float(i) for i in range(1000)]
    assert regime._quantile(xs, 0.5) == pytest.approx(499.5)
    assert regime._quantile(xs, 0.0) == 0.0
    assert regime._quantile(xs, 1.0) == 999.0


def test_quantile_refuses_short_sample():
    assert regime._quantile([1.0, 2.0], 0.5) is None


# --------------------------------------------------------------- 对齐

def test_ratio_keeps_only_common_dates():
    """股债比值的分母必须同日。少一天就少一个点，绝不能拿前一天的债顶今天。"""
    a = [("2024-01-02", 100.0), ("2024-01-03", 110.0), ("2024-01-04", 120.0)]
    b = [("2024-01-02", 100.0), ("2024-01-04", 200.0)]
    out = regime._ratio(a, b)
    assert [d for d, _ in out] == ["2024-01-02", "2024-01-04"]
    assert out[1][1] == pytest.approx(0.6)


def test_ratio_skips_zero_denominator():
    a = [("d1", 1.0)]
    b = [("d1", 0.0)]
    assert regime._ratio(a, b) == []


def test_normalize_uses_first_day():
    out = regime._normalize([("d1", 2.0), ("d2", 3.0)])
    assert [round(v, 6) for _, v in out] == [1.0, 1.5]


def test_normalize_returns_empty_on_zero_anchor():
    """锚点为 0 时不能除 —— 返回空比返回 inf 好。"""
    assert regime._normalize([("d1", 0.0), ("d2", 1.0)]) == []


# --------------------------------------------------------------- 年化

def test_rolling_annualized_is_geometric():
    """126 个交易日涨 10% → 年化必须 ≈21%（1.1²−1），不是 10%。
    窗口取半年就是为了让"区间涨幅"和"年化"不同值 —— 用 252 天两者恰好相等，
    变异成 p1/p0-1 也测不出来。"""
    rows = _series([100.0 * (1.1 ** (i / 126)) for i in range(127)])
    out = regime._rolling_annualized(rows, 126)
    assert len(out) == 1
    assert out[0][1] == pytest.approx(0.21, abs=1e-6)


def test_rolling_annualized_skips_short_window():
    assert regime._rolling_annualized(_series([1.0, 2.0]), 252) == []


# --------------------------------------------------------------- 胜率

def test_forward_stats_win_rate_and_avg():
    closes = [1.0, 1.1, 1.2, 1.3, 1.4, 1.5]
    rows = _series(closes)
    f = regime._forward_stats(rows, [0, 1], [2])
    assert f["2d"]["n"] == 2
    # 1.2/1.0-1=0.2 与 1.3/1.1-1=0.1818，都为正
    assert f["2d"]["win_rate"] == 1.0
    assert f["2d"]["avg"] == pytest.approx((0.2 + 1.3 / 1.1 - 1) / 2, abs=1e-4)


def test_forward_stats_labels_horizons():
    rows = _series([1.0] * 600)
    f = regime._forward_stats(rows, [0], [125, 250, 500])
    assert set(f) == {"6m", "1y", "2y"}


def test_forward_stats_drops_unfinished_horizon():
    """持有期超出序列末尾的样本不计入 —— 不能用"还没发生"算胜率。"""
    rows = _series([1.0, 1.0, 1.0])
    f = regime._forward_stats(rows, [2], [250])
    assert f["1y"]["n"] == 0
    assert f["1y"]["win_rate"] is None


# --------------------------------------------------------------- 去重

def test_dedupe_merges_signals_within_cooldown():
    """同一次探底会连续多日触发，不去重会把一次底算成十次，
    于是"历史胜率"里塞满同一个事件的重复样本。"""
    sig = [True] * 5 + [False] * 60 + [True] * 3
    idx = regime._dedupe([f"d{i}" for i in range(len(sig))], sig)
    assert idx == [0, 65]


def test_dedupe_keeps_signals_beyond_cooldown():
    sig = [True] + [False] * (regime.COOLDOWN - 1) + [True]
    idx = regime._dedupe([f"d{i}" for i in range(len(sig))], sig)
    assert idx == [0, regime.COOLDOWN]


# --------------------------------------------------------------- 灯

def test_lights_are_six_and_unique():
    keys = [x["key"] for x in regime.LIGHTS]
    assert len(keys) == len(set(keys)) == 8


def test_light_threshold_matches_rule_direction():
    """每盏灯的 threshold 必须和 rule 文字同向。
    写反了不会报错，只会让"命中"在错误的一端点亮。"""
    for l in regime.LIGHTS:
        rule = l["rule"]
        if "分位" in rule and "≤" in rule:
            assert l["threshold"] <= 0.5, l["key"]
        elif "分位" in rule and "≥" in rule:
            assert l["threshold"] >= 0.5, l["key"]
        elif l["key"] == "pcr":
            assert 0 < l["threshold"] < 1.0, l["key"]
        elif l["key"] == "net_new_high":
            assert l["threshold"] < 0, l["key"]


def test_position_has_three_blocks():
    """聚合结果必须同时有三块；缺一块界面就只剩半张图。"""
    import inspect
    src = inspect.getsource(regime.position)
    for k in ("lights", "equity_bond", "style"):
        assert f'"{k}"' in src


# --------------------------------------------------------------- 长历史日线兜底
#
# 风格轮动要十年以上的日线。2026-12-06 实测东财 push2his RemoteDisconnected、
# 腾讯 ifzq HTTP 501 同时发生 —— 只挂腾讯时整块风格轮动空白，界面像功能没做。

class _Resp:
    def __init__(self, payload=None, text: str = "", status: int = 200):
        self._payload = payload
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status

    def json(self):
        return self._payload


def test_sohu_full_parses_descending_rows_to_ascending(monkeypatch):
    body = ('[{"status":0,"hq":['
            '["2026-12-04","2483.87","2354.09","-110.42","-4.48%"],'
            '["2026-12-03","2464.46","2464.51","-1.0","-0.04%"],'
            '["2026-12-02","x","bad","0","0%"]'
            ']}]')
    monkeypatch.setattr(regime.sources, "_http_get",
                        lambda *a, **k: _Resp(text=body))
    rows = regime._sohu_full("399006", "sz", "2010-01-01")
    # 倒序报文必须被排成正序，坏行丢掉不补
    assert [d for d, _ in rows] == ["2026-12-03", "2026-12-04"]
    assert rows[-1][1] == pytest.approx(2354.09)


def test_long_daily_falls_back_to_sohu_when_tencent_fails(monkeypatch):
    def fake_tencent(*a, **k):
        raise regime.RegimeError("腾讯日K HTTP 501")

    calls = []

    def fake_sohu(code, market, start):
        calls.append(code)
        return [("2026-12-04", 2354.09)]

    monkeypatch.setattr(regime, "_tencent_full", fake_tencent)
    monkeypatch.setattr(regime, "_sohu_full", fake_sohu)
    rows = regime._long_daily("399006", "sz", "2016-01-01")
    assert calls == ["399006"]
    assert rows == [("2026-12-04", 2354.09)]


def test_long_daily_reports_both_failures(monkeypatch):
    def boom(name):
        def f(*a, **k):
            raise regime.RegimeError(name)
        return f
    monkeypatch.setattr(regime, "_tencent_full", boom("腾讯日K HTTP 501"))
    monkeypatch.setattr(regime, "_sohu_full", boom("搜狐历史 HTTP 502"))
    with pytest.raises(regime.RegimeError) as ei:
        regime._long_daily("399006", "sz", "2016-01-01")
    msg = str(ei.value)
    assert "腾讯" in msg and "搜狐" in msg      # 两家都点名，不吞掉原因


def test_csi_full_retries_once_before_giving_up(monkeypatch):
    """中证官网单次失败要重试，不能一次抖动就让整块界面空掉。"""
    calls = {"n": 0}

    def fake_fetch(code):
        calls["n"] += 1
        if calls["n"] == 1:
            raise regime.RegimeError("中证指数官网 HTTP 502")
        return [("2026-12-04", 100.0)]

    monkeypatch.setattr(regime, "_csi_fetch", fake_fetch)
    monkeypatch.setattr(regime, "_read_cache", lambda name: None)
    monkeypatch.setattr(regime, "_write_cache", lambda name, rows: None)
    assert regime._csi_full("000922") == [("2026-12-04", 100.0)]
    assert calls["n"] == 2


def test_style_rotation_falls_back_to_tencent_when_csi_is_down(monkeypatch):
    """中证官网挂了，"风格轮动"不能整块消失。

    实测血证：同一天三次契约校验里红过一次，报的正是 `style.ratio` 等字段缺失 ——
    中证官网是单点，抖一下前端就看见一块空白，而腾讯有同一只指数可顶。
    """
    days = [f"2026-01-{i:02d}" for i in range(1, 32)]

    def csi_down(code):
        raise regime.RegimeError("中证指数官网 HTTP 502")

    def fake_long(code, market, start):
        if code == "399006":
            return [(d, 2000.0 + i) for i, d in enumerate(days)]
        assert (code, market) == ("000922", "sh"), "红利兜底必须打腾讯 sh000922"
        return [(d, 1000.0 + i * 0.5) for i, d in enumerate(days)]

    monkeypatch.setattr(regime, "_csi_full", csi_down)
    monkeypatch.setattr(regime, "_long_daily", fake_long)
    monkeypatch.setattr(regime, "MIN_SAMPLES", 5)

    r = regime.style_rotation()
    assert "error" not in r, r
    assert r["ratio"] > 0 and r["zone"] in ("偏红利", "偏成长", "中性")
    # 用了兜底就必须说清楚，不能让用户以为这就是中证官网的数
    assert "腾讯" in r["source"] and "兜底" in r["note"]
