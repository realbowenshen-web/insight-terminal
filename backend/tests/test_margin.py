"""个股两融：字段映射、连续净买入、以及「不适用 ≠ 取不到」。"""
import pytest

from app import margin


def _raw(**kw):
    base = {
        "DATE": "2026-12-04 00:00:00", "SPJ": 1513.0, "ZDF": 1.8855,
        "RZYE": 14430769948.0, "RZMRE": 439747128.0, "RZCHE": 705787103.0,
        "RZJME": -266039975.0, "RZJME3D": -20281934.0, "RZJME5D": 288174960.0,
        "RZJME10D": 129240442.0, "RQYL": 241918.0, "RQYE": 366021934.0,
        "RQJMG": -9668.0, "RZRQYE": 14796791882.0,
        "RZYEZB": 0.76297835, "SZ": 1891373462313.0,
    }
    base.update(kw)
    return base


def _fake(monkeypatch, rows):
    monkeypatch.setattr(margin, "_get_json",
                        lambda *a, **k: {"result": {"data": rows}})


def test_maps_source_fields_without_rescaling(monkeypatch):
    """金额原样（元），`RZYEZB` 是百分数 —— 再乘 100 就成 76%。"""
    _fake(monkeypatch, [_raw(), _raw(DATE="2026-12-03 00:00:00", RZYE=1.5e10)])
    out = margin.stock_margin("600519", "sh", 20)
    assert out["applicable"] is True
    latest = out["latest"]
    assert latest["date"] == "2026-12-04"
    assert latest["fin_balance"] == pytest.approx(1.4430769948e10)
    assert latest["fin_balance_pct_cap"] == pytest.approx(0.76297835)
    # 3/5/10 日是源方滚动合计，必须原样透传，不能拿单日净买入去累加
    assert latest["fin_net_10d"] == pytest.approx(129240442.0)


def test_empty_result_means_not_a_margin_target(monkeypatch):
    """非两融标的源返回 `success=false` + 「返回数据为空」（603999 实测）。

    这是「不适用」，不是 502。报成故障，用户会在两融名单外的票上反复点重试，
    以为网络坏了。
    """
    monkeypatch.setattr(margin, "_get_json",
                        lambda *a, **k: {"result": None, "success": False,
                                         "message": "返回数据为空"})
    out = margin.stock_margin("603999", "sh", 20)
    assert out["applicable"] is False
    assert "融资融券标的" in out["reason"]
    assert out["rows"] == [] and out["latest"] is None


def test_source_rejection_is_not_an_empty_set(monkeypatch):
    """🔴 `success=false` 有两种含义，只能靠 message 分。

    报表配置写错也回 `success=false`。不校验就把它读成「这只票没有两融」，
    等于把源故障伪装成"本来就没有" —— 这正是本仓最忌讳的失败形态。
    """
    from app.sources import SourceError

    monkeypatch.setattr(margin, "_get_json",
                        lambda *a, **k: {"result": None, "success": False,
                                         "message": "报表配置不存在,RPTA_WEB_RZRQ_GGMX"})
    with pytest.raises(SourceError) as ei:
        margin.stock_margin("600519", "sh", 20)
    assert "报表配置不存在" in str(ei.value)


def test_streak_counts_consecutive_days_only():
    assert margin._streak([1, 2, 3, -1]) == 3
    assert margin._streak([-1, -2, 3]) == -2
    # 0 既不是买入也不是卖出：算进任何一边都会把「连买 3 天」说成假话
    assert margin._streak([0, -1, -2]) == 0
    assert margin._streak([1, 0, 2]) == 1
    assert margin._streak([]) == 0


def test_trend_uses_whole_window_and_separates_zero(monkeypatch):
    rows = [
        _raw(DATE="2026-12-04 00:00:00", RZYE=100.0, RZJME=5.0),
        _raw(DATE="2026-12-03 00:00:00", RZYE=110.0, RZJME=0.0),
        _raw(DATE="2026-12-02 00:00:00", RZYE=120.0, RZJME=-3.0),
    ]
    _fake(monkeypatch, rows)
    out = margin.stock_margin("600519", "sh", 20)
    t = out["trend"]
    assert t["window"] == 3
    assert t["fin_balance_change"] == pytest.approx(-20.0)
    assert t["fin_balance_change_pct"] == pytest.approx(-16.6667, abs=1e-3)
    assert t["net_positive_days"] == 1
    assert t["net_negative_days"] == 1  # 0 那天两边都不算
    assert t["streak"] == 1


def test_truncation_is_visible(monkeypatch):
    """请求 60 天、源只给 3 天时，`requested` 与 `returned` 都要回传。"""
    _fake(monkeypatch, [_raw()])
    out = margin.stock_margin("600519", "sh", 60)
    assert out["requested"] == 60
    assert out["returned"] == 1
