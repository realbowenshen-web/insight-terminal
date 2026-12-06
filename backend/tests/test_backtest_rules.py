"""回测引擎的 A 股约束守卫（纯内存，不打网）。

这些用例存在的理由：回测最容易被"看起来对"骗过去 ——
零成交、天天满仓、曲线漂亮，都可能是引擎静默跳过了约束。
每条用例都对着一条**会毁掉可信度**的假设：
  1. 信号在收盘产生 ⇒ 成交必须在**次日开盘**（否则是未来函数）；
  2. 一字涨停不可买、跌停不可卖（否则回测收益虚高）；
  3. T+1：当日买当日不可卖（含止损）；
  4. 费用必须真扣（佣金最低 5 元、印花税只在卖出、过户费双边）；
  5. 买不起一手必须报警，不能静默零成交。
"""
from __future__ import annotations

import pytest

from app.backtest import BacktestConfig, Backtester, Bar, CostModel


def make_bars(n: int = 80, price: float = 10.0, step: float = 0.0) -> list[Bar]:
    """构造 n 根平盘/斜坡日K。prev_close 显式给出，涨跌停判定才有依据。"""
    bars: list[Bar] = []
    prev = None
    for i in range(n):
        close = round(price + i * step, 2)
        bars.append(Bar(date=f"2026-01-{i + 1:02d}", open=close, close=close,
                        high=close, low=close, prev_close=prev))
        prev = close
    return bars


def make_bars_gap(n: int = 80, base: float = 10.0, step: float = 0.01,
                  gap: float = 0.30) -> list[Bar]:
    """开盘价与收盘价**必须有差**的日K。

    血证：用全平盘的 bars 测"次日开盘成交"，把 engine 的 bar.open 改成 bar.close
    用例照样通过 —— 因为 open == close，判据根本没牙。
    """
    bars: list[Bar] = []
    prev = None
    for i in range(n):
        close = round(base + i * step, 2)
        op = round(close + gap, 2)
        bars.append(Bar(date=f"2026-01-{i + 1:02d}", open=op, close=close,
                        high=round(op + 0.1, 2), low=round(close - 0.1, 2),
                        prev_close=prev))
        prev = close
    return bars


def hold_after(i0: int):
    """i >= i0 之后一直想满仓。"""
    def fn(bars, i, ctx):  # noqa: ANN001
        return 1.0 if i >= i0 else 0.0
    return fn


# ---------------- 1. 次日开盘成交（无未来函数）----------------

def test_signal_fills_on_next_open_not_same_close():
    bars = make_bars_gap(80)
    res = Backtester("600519", bars, hold_after(5)).run()
    assert res.trades, "应当至少成交一次"
    buy = res.trades[0]
    # 信号在 i=5 收盘产生 ⇒ 最早只能在 i=6 成交
    assert buy.date == bars[6].date, f"成交日 {buy.date} 不是信号次日 {bars[6].date}"
    assert buy.date != bars[5].date, "不得用当日收盘/开盘价成交（未来函数）"
    # 买入价 = 次日开盘 × (1 + 滑点 5bp)；开盘与收盘有 0.3 元差，足以区分两者
    assert buy.price == pytest.approx(bars[6].open * 1.0005, abs=0.002)
    assert abs(buy.price - bars[6].close * 1.0005) > 0.1, \
        "判据失效：本例开盘价与收盘价太接近，区分不出用哪个价成交"


# ---------------- 2. 一字涨停不可买 ----------------

def test_yizi_limit_up_blocks_buy():
    bars = make_bars(80, price=10.0)
    prev = bars[5].close
    lim = round(prev * 1.10, 2)          # 一字涨停价
    bars[6] = Bar(bars[6].date, open=lim, close=lim, high=lim, low=lim,
                  prev_close=prev)
    res = Backtester("600519", bars, hold_after(5)).run()
    assert all(t.date != bars[6].date for t in res.trades), \
        "一字涨停当日不应有任何成交"
    assert any("一字涨停" in w for w in res.warnings), res.warnings
    # 次日打开后仍可买 —— 说明只是"挡了一天"，不是整体失灵
    assert any(t.action == "buy" for t in res.trades)


def test_yizi_limit_down_blocks_sell():
    bars = make_bars(80, price=10.0)
    # i=6 买入，i=7 一字跌停（此时不该卖得掉）
    prev7 = bars[6].close
    lim = round(prev7 * 0.90, 2)
    bars[7] = Bar(bars[7].date, open=lim, close=lim, high=lim, low=lim,
                  prev_close=prev7)

    def sig(bars, i, ctx):  # noqa: ANN001
        return 1.0 if i < 6 else 0.0     # i>=6 就想清仓

    res = Backtester("600519", bars, sig).run()
    assert all(t.date != bars[7].date for t in res.trades)
    assert any("一字跌停" in w for w in res.warnings), res.warnings


# ---------------- 3. T+1 ----------------

def test_t_plus_1_blocks_same_day_stop_loss():
    bars = make_bars(80, price=10.0)
    d = bars[6].date
    # 当日开盘 10.0 买入，盘中砸到 9.0（远超 -8% 止损）
    bars[6] = Bar(d, open=10.0, close=9.5, high=10.0, low=9.0,
                  prev_close=bars[5].close)
    bars[7] = Bar(bars[7].date, open=9.6, close=9.4, high=9.7, low=9.0,
                  prev_close=9.5)
    res = Backtester("600519", bars, hold_after(5)).run()
    buys = [t for t in res.trades if t.action == "buy"]
    sells_same_day = [t for t in res.trades if t.action == "sell" and t.date == d]
    assert buys and buys[0].date == d
    assert not sells_same_day, "T+1：当日买入不得当日卖出（含止损）"
    sells = [t for t in res.trades if t.action == "sell"]
    assert sells and sells[0].date == bars[7].date, "止损应推迟到次日"
    assert sells[0].reason == "stop_loss"


# ---------------- 4. 费用真的扣了 ----------------

def test_fees_charged_on_both_sides():
    bars = make_bars(80, price=10.0)
    cfg = BacktestConfig(initial_cash=100_000.0)
    res = Backtester("600519", bars, hold_after(5), cfg).run()
    buy = res.trades[0]
    c = CostModel()
    expect_buy_fee = (max(buy.amount * c.commission_rate, c.min_commission)
                      + buy.amount * c.transfer_fee_rate)
    assert buy.fee == pytest.approx(expect_buy_fee, abs=0.02)

    sell = [t for t in res.trades if t.action == "sell"][0]
    expect_sell_fee = (max(sell.amount * c.commission_rate, c.min_commission)
                       + sell.amount * c.stamp_tax_rate
                       + sell.amount * c.transfer_fee_rate)
    assert sell.fee == pytest.approx(expect_sell_fee, abs=0.02)
    # 印花税只在卖出侧：卖出费必然大于同额买入费
    assert expect_sell_fee > expect_buy_fee

    # 平盘价进出 + 滑点 + 双边费用 ⇒ 必然亏，不能出现"零成本打平"
    assert res.stats["total_return"] < 0


# ---------------- 5. 买不起一手必须报警，不许静默 ----------------

def test_lot_blocked_is_reported_not_silent():
    bars = make_bars(80, price=1500.0)   # 一手 = 15 万 > 10 万本金
    res = Backtester("600519", bars, hold_after(5)).run()
    assert res.trades == [], "资金不足一手时不应有成交"
    assert any("资金不足一手" in w for w in res.warnings), res.warnings
    # 警告里必须写清"一手要多少钱"，否则用户不知道该调多少
    assert any("150,0" in w for w in res.warnings), res.warnings


def test_lot_cash_needed_actually_unblocks_a_trade():
    """提示里那个本金数字必须**真的能成交**。

    只报"一手 15 万"是个假答案：策略按 0.3 权重下单时，把本金调到 15 万
    仍然买不起一手，用户照着改完还是零成交 —— 比不提示更让人怀疑软件坏了。
    """
    bars = make_bars(80, price=1500.0)

    def third(bars, i, ctx):  # noqa: ANN001
        return 0.3 if i >= 5 else 0.0

    res = Backtester("600519", bars, third).run()
    assert res.trades == [] and res.lot_blocked > 0
    assert res.lot_cash_needed > res.min_lot_cost, "按权重下单所需本金必须高于一手成本"

    again = Backtester("600519", bars, third,
                       BacktestConfig(initial_cash=res.lot_cash_needed)).run()
    assert again.trades, "按提示的本金重跑必须真的买得起一手"
    assert again.lot_blocked == 0


def test_lot_warning_does_not_promise_capital_after_trades():
    """已经成交过还说"把本金调到 X" = 让用户换一道题重做。

    血证：600519 用 10 万跑是 0 成交，界面建议 12.54 万；照改后成交 4 笔，
    却又冒出"119 次被挡，建议 13.08 万"。每次点完都还有下一次，用户只会
    以为软件在耍他 —— 而那些被挡的是卖出后价格上行、现金接不上一手。
    """
    from app.backtest import _lot_warning

    no_trade = _lot_warning(180, 125262.6, 125400.0, 100000.0, bought=False)
    assert "把初始资金调到" in no_trade and "180" in no_trade

    traded = _lot_warning(119, 130566.0, 130800.0, 125400.0, bought=True)
    assert "把初始资金调到" not in traded, traded
    assert "现金不足一手" in traded and "119" in traded


def test_lot_cash_needed_unblocks_every_signal_not_just_the_cheapest():
    """提示的金额要一次到位，不能"点一次还差一点"。

    血证：600519 真实回测里，10 万本金被挡，界面给 12.54 万；照着重跑后
    仍有 119 次被挡（价格上行后一手变成 13.06 万）—— 用户被拖进反复加钱的
    无底洞，每次都以为"再点一下就好"。
    """
    bars = make_bars(80, price=1500.0, step=20.0)   # 价格一路上行，一手越来越贵

    def half(bars, i, ctx):  # noqa: ANN001
        return 1.0 if i >= 5 else 0.0

    res = Backtester("600519", bars, half).run()
    assert res.lot_blocked > 0 and res.trades == []

    again = Backtester("600519", bars, half,
                       BacktestConfig(initial_cash=res.lot_cash_needed)).run()
    assert again.lot_blocked == 0, (
        f"按提示本金 {res.lot_cash_needed:.0f} 重跑仍有 {again.lot_blocked} 次被挡")


# ---------------- 6. 样本外分片 ----------------

def test_oos_slice_present_and_bounded():
    bars = make_bars(100, price=10.0, step=0.01)
    res = Backtester("600519", bars, hold_after(10),
                     BacktestConfig(train_ratio=0.7)).run()
    assert res.oos_stats is not None
    assert res.oos_stats["days"] == 30
    assert sum(1 for p in res.equity_curve if p["in_oos"]) == 30
