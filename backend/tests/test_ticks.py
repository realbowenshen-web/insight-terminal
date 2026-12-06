"""逐笔成交：方向映射、金额估算、科创板不给金额、大单阈值按该股自己定。"""
import pytest

from app import ticks
from app.sources import SourceError


def _fake(monkeypatch, rows):
    monkeypatch.setattr(ticks, "_get_json",
                        lambda *a, **k: {"data": {"details": rows}})


def test_maps_time_price_lots_and_side(monkeypatch):
    """`2` 是主动买、`1` 是主动卖；其它当中性，不按涨跌反推。"""
    _fake(monkeypatch, [
        "09:30:01,1500.00,10,8,2",
        "09:30:04,1500.00,5,5,1",
        "09:30:07,1500.00,1,1,4",
    ])
    out = ticks.stock_ticks("600519", "sh", 50)
    rows = out["rows"]
    assert [r["side"] for r in rows] == ["buy", "sell", "neutral"]
    assert rows[0]["price"] == pytest.approx(1500.0)
    assert rows[0]["lots"] == pytest.approx(10)
    assert rows[0]["deals"] == pytest.approx(8)


def test_amount_uses_100_shares_per_lot(monkeypatch):
    """1 手 = 100 股。少乘 100 会让「今天净流入」小两个数量级。"""
    _fake(monkeypatch, ["09:30:01,100.00,10,8,2"])
    out = ticks.stock_ticks("600519", "sh", 50)
    assert out["rows"][0]["amount"] == pytest.approx(100_000.0)
    assert out["stats"]["buy_amount"] == pytest.approx(100_000.0)


def test_star_market_has_no_amount(monkeypatch):
    """科创板按股递增，手数口径不可靠 ⇒ 只给手数与方向，不给金额。

    给一个错金额比不给更糟：用户会拿它去和龙虎榜的成交额对账。
    """
    _fake(monkeypatch, ["09:30:01,50.00,200,3,2"])
    out = ticks.stock_ticks("688981", "sh", 50)
    assert out["rows"][0]["amount"] is None
    assert out["stats"]["buy_amount"] is None
    assert out["stats"]["net_amount"] is None
    assert any("科创板" in n for n in out["notes"])


def test_big_order_threshold_follows_the_stock(monkeypatch):
    """大单阈值按该股逐笔中位数 ×20（不低于 50 手），不写死一个手数。

    写死 100 手，股价 1500 元的票「一手 15 万」永远算大单，低价股永远没有大单。
    """
    rows = ["09:30:0%d,10.00,2,1,2" % i for i in range(9)]
    rows.append("09:31:00,10.00,400,1,2")
    _fake(monkeypatch, rows)
    out = ticks.stock_ticks("000001", "sz", 50)
    st = out["stats"]
    assert st["median_lots"] == pytest.approx(2)
    assert st["big_threshold_lots"] == pytest.approx(50)   # 2×20=40，被 50 托底
    assert st["big_count"] == 1
    assert st["big_buy_lots"] == pytest.approx(400)


def test_empty_is_an_error_not_an_empty_table(monkeypatch):
    """未开盘/停牌/非交易日：源方回空。这不是「今天没有成交」，要报出来。"""
    _fake(monkeypatch, [])
    with pytest.raises(SourceError) as ei:
        ticks.stock_ticks("600519", "sh", 50)
    assert "逐笔" in str(ei.value)


def test_rows_are_sorted_ascending(monkeypatch):
    """源方顺序不可靠时按时间重排：最新一笔必须在最后，界面上才叫「最近」。"""
    _fake(monkeypatch, ["09:31:00,10.00,5,1,2", "09:30:00,10.00,5,1,2"])
    out = ticks.stock_ticks("600519", "sh", 50)
    assert [r["time"] for r in out["rows"]] == ["09:30:00", "09:31:00"]
