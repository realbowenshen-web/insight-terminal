"""自建策略的判据校验。

这一组的重点不是"能不能跑"，而是**判据有没有被悄悄改掉**：
趋势拐点的穿越触发、情绪顶底的 50 分界、KD 极值的"同一个坑只报一次"，
三条都是 App 里用户在用的判据，移植过来必须逐条钉死。
"""
from __future__ import annotations

import pytest

from app import strategies as st
from app.backtest import Bar


def _bars(closes: list[float], highs=None, lows=None, vols=None) -> list[Bar]:
    highs = highs or [c * 1.01 for c in closes]
    lows = lows or [c * 0.99 for c in closes]
    vols = vols if vols is not None else [1e6] * len(closes)
    return [
        Bar(date=f"2025-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
            open=c, close=c, high=h, low=l, volume=v)
        for i, (c, h, l, v) in enumerate(zip(closes, highs, lows, vols))
    ]


def _wave(start: float = 10.0, peak: float = 50.0, floor: float = 10.0,
          end: float = 60.0, seg=(60, 60, 80)) -> list[float]:
    """涨→跌→再涨过前高。

    为什么不直接用 V 型：策略的买点是"**穿越进入**底部区"。从第一根就在
    下跌趋势里的序列，KD 一开始就贴着 0，根本没有"从上面掉下来"那一刻，
    于是永远不出买点 —— 那是数据的问题，不是判据的问题。真实行情里
    底部之前一定有高位，所以这里必须造成有涨有跌的波形。
    """
    a, b, c, d = start, peak, floor, end
    xs = [a + (b - a) * i / seg[0] for i in range(seg[0])]
    xs += [b + (c - b) * i / seg[1] for i in range(seg[1])]
    xs += [c + (d - c) * i / seg[2] for i in range(seg[2])]
    return xs


# ---------------------------------------------------------------- 通达信口径

def test_tqsma_is_recursive_not_window_mean():
    """通达信 SMA(X,N,M) 带记忆：`Y=(M*X+(N-M)*Y')/N`。

    拿普通均值顶替，第 3 个值就会分岔（简单均值 2.0 vs 递归 1.55），
    整条动能曲线跟着平移，穿越阈值的位置全变。
    """
    out = st._tqsma([1.0, 2.0, 3.0], 5, 1)
    assert out[0] == 1.0
    assert out[1] == pytest.approx((2 + 4 * 1) / 5)          # 1.2
    assert out[2] == pytest.approx((3 + 4 * 1.2) / 5)        # 1.56


def test_rsv_returns_neutral_when_range_is_zero():
    """恒价标的 HHV=LLV，分母为 0。必须回 50（中性）。

    回 0 的话 RSV 恒贴地 → KD 恒贴地 → "坑底"条件天天成立，一天误报几十次。
    """
    flat = [10.0] * 30
    rsv = st._rsv(flat, flat, flat, 10)
    assert rsv[-1] == 50.0


def test_rsv_is_none_before_window_fills():
    """窗口没填满就是 None，不拿半截窗口凑一个"看起来正常"的值。"""
    close = [float(i) for i in range(5, 30)]
    assert st._rsv(close, close, close, 10)[8] is None
    assert st._rsv(close, close, close, 10)[9] is not None


# ---------------------------------------------------------------- 趋势拐点

def test_trend_pivot_buys_when_crossing_into_bottom():
    """下跌途中动能掉进 10 以下那一天报买点，且整段下跌只报一次。"""
    fn = st.trend_pivot(bottom=10, top=80)
    bars = _bars(_wave())
    ctx = {"shares": 0}
    hits = [i for i in range(60, 120) if fn(bars, i, ctx) > 0]
    assert len(hits) == 1, f"下跌段应只穿越一次，实际 {hits}"
    # 已在底部区里横着的后续几根不许重复报
    assert all(fn(bars, i, ctx) == 0 for i in range(hits[0] + 1, hits[0] + 4))


def test_trend_pivot_holds_until_top_zone():
    """买入后一直持有，直到动能冲进顶部区才卖 —— 不许半路自己平掉。"""
    fn = st.trend_pivot(bottom=10, top=80)
    bars = _bars(_wave())
    bought = next(i for i in range(60, 120) if fn(bars, i, {"shares": 0}) > 0)
    after = [fn(bars, i, {"shares": 100}) for i in range(bought + 1, bought + 40)]
    assert all(x > 0 for x in after), "没到顶部区就平仓 = 策略被改坏了"


def test_trend_pivot_sells_when_crossing_into_top_zone():
    """动能冲上 80 以上那一天卖出。"""
    fn = st.trend_pivot(bottom=10, top=80)
    bars = _bars(_wave())
    ctx = {"shares": 100}
    sold = [i for i in range(130, len(bars)) if fn(bars, i, ctx) == 0]
    assert sold, "创出新高后动能应该进入顶部区并给出卖点"


def test_trend_pivot_zero_volume_bars_are_skipped():
    """零成交的僵尸标的不出买点：那种价格不是"市场定的"。"""
    closes = _wave()
    vols = [1e6] * len(closes)
    for i in range(len(vols)):
        vols[i] = 0
    fn = st.trend_pivot(bottom=10, top=80)
    bars = _bars(closes, vols=vols)
    assert all(fn(bars, i, {"shares": 0}) == 0 for i in range(45, len(bars)))


# ---------------------------------------------------------------- 情绪顶底

def test_sentiment_buys_below_midline_only():
    """情绪在 50 以下拐头才买；50 以上拐头是卖点。

    这条是策略的全部意义：在 50 上方"拐头向上"是追高，不是抄底。
    """
    fn = st.sentiment_turn(n=60, smooth=6)
    bars = _bars(_wave())
    ctx = {"shares": 0}
    buys = [i for i in range(70, len(bars)) if fn(bars, i, ctx) > 0]
    assert buys, "跌势尾声情绪拐头应该有买点"
    # **每一个**买点当天的情绪值都必须低于 50 —— 不是"第一个碰巧低于"
    close = [b.close for b in bars]
    high = [b.high for b in bars]
    low = [b.low for b in bars]
    emo = st.ind.sma(st._rsv(high, low, close, 60), 6)
    over = [(i, round(emo[i], 1)) for i in buys if emo[i] is not None and emo[i] >= 50]
    assert not over, f"50 上方也出了买点（追高）: {over[:5]}"


def test_sentiment_does_not_buy_on_the_way_down():
    """一路下跌（情绪单调下行，没有拐头）不许出买点 —— 接飞刀不是策略。"""
    closes = [50 - i * 0.2 for i in range(160)]
    fn = st.sentiment_turn(n=60, smooth=6)
    bars = _bars(closes)
    assert all(fn(bars, i, {"shares": 0}) == 0 for i in range(70, len(bars)))


# ---------------------------------------------------------------- KD 极值

def test_kd_extreme_fires_once_per_pit():
    """同一个坑里只报第一次抬头。

    判据里的 `REF(KD,1) <= REF(KD,2)` 要求前一根还在往下探；少了它，
    底部横盘期间会天天喊买，用户会以为策略坏了。
    """
    fn = st.kd_extreme()
    bars = _bars(_wave())
    hits = [i for i in range(105, 150) if fn(bars, i, {"shares": 0}) > 0]
    assert len(hits) == 1, f"同一个坑只该报一次，实际 {hits}"


def test_kd_extreme_never_buys_on_monotonic_rise():
    """单边上涨时 KD 贴顶，不该出现"坑底"买点。"""
    closes = [10 + i * 0.1 for i in range(220)]
    fn = st.kd_extreme()
    bars = _bars(closes)
    assert all(fn(bars, i, {"shares": 0}) == 0 for i in range(110, len(bars)))


# ---------------------------------------------------------------- 触发时间线

def _inject(monkeypatch, name: str, fn) -> None:
    """往注册表塞一条只为用例存在的策略。

    为什么不拿真实策略凑样本：要验的是"未到期的样本怎么算"，
    用 ma_cross 得先找到"最后一个买点恰好在末根"的数据，那种赌运气的
    用例一旦行情变了就静默失效（变异时根本不报红，等于没有守卫）。
    """
    monkeypatch.setitem(st.STRATEGIES, name,
                        {"name": name, "fn": lambda: fn, "desc": "", "params": {}})


def test_events_leaves_unmatured_lookahead_null(monkeypatch):
    """末根才触发的买点，后面没有第 5 根 ⇒ after 必须是 None。

    拿"至今涨幅"顶上，等于把 1 天和 5 天混成一个数，用户会以为信号立刻见效。
    """
    bars = _bars(_wave()[:120])
    last = len(bars) - 1

    def only_last(bs, i, ctx):
        return 1.0 if i == last else 0.0

    _inject(monkeypatch, "only_last", only_last)
    out = st.events(bars, "only_last", None, limit=5, lookahead=5)
    assert out["events"][0]["side"] == "buy"
    assert out["events"][0]["after"] is None


def test_events_hit_rate_ignores_pending_samples(monkeypatch):
    """胜率分母只算已到期的买点。

    一个 5 日后上涨的成熟买点 + 一个末根刚触发、还没到期的买点 ⇒ 胜率 100%。
    把未到期的按 0（或按"至今"）算进去，会得到 50% —— 近期信号被凭空打折。
    """
    bars = _bars(_wave())          # 末段是上涨，成熟买点才可能为正
    last = len(bars) - 1
    mature = last - 10

    def two_buys(bs, i, ctx):
        return 1.0 if i in (mature, last) else 0.0

    _inject(monkeypatch, "two_buys", two_buys)
    out = st.events(bars, "two_buys", None, limit=10, lookahead=5)
    buys = [e for e in out["events"] if e["side"] == "buy"]
    assert len(buys) == 2, out["events"]
    mature_row = [e for e in out["events"] if e["date"] == bars[mature].date][0]
    assert mature_row["after"] is not None and mature_row["after"] > 0
    assert out["hit_rate"] == pytest.approx(1.0)


def test_every_registered_strategy_runs_on_real_shaped_bars():
    """注册表里的每一条都必须能在正常长度的序列上跑完，不许抛异常。

    新增策略忘了处理 None / 空列表，会让回测批量对比整块 500。
    """
    bars = _bars(_wave())
    for key in st.STRATEGIES:
        fn = st.build(key)
        for i in (60, 130, len(bars) - 1):
            pos = fn(bars, i, {"shares": 0})
            assert pos is None or 0.0 <= pos <= 1.0, f"{key} 在 i={i} 返回 {pos}"


# ---------------------------------------------------------------- Bar 构造

def test_bars_from_rows_falls_back_to_close_not_zero():
    """最高/最低缺失时用收盘价顶替，不许补 0。

    一根 high=0 的 K 线会让 HHV(H,34) 变成 0，RSV 的分子分母一起塌，
    KD/动能全线失真且**不报错** —— 表现只是"策略再也不出信号了"。
    """
    from app.main import _bars_from_rows

    rows = [("2026-01-05", None, 10.0, None, None, 1e6),
            ("2026-01-06", 11.0, 10.5, 11.2, 10.3, 1e6)]
    bars = _bars_from_rows(rows)
    assert bars[0].open == 10.0 and bars[0].high == 10.0 and bars[0].low == 10.0
    assert bars[1].high == 11.2
    # 收盘缺失的整根剔除，不参与任何计算
    assert len(_bars_from_rows([("2026-01-07", 1.0, None, 1.0, 1.0, 0)])) == 0
