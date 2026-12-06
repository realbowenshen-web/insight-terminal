"""组合评估 + 资金面口径。

组合这一层最容易出的不是算错，而是**悄悄少算**：取不到价的标的被丢掉，
总市值凭空缩水；或者为了排序把历史极值当成当日数据。这组用例专门盯这些。
"""
from __future__ import annotations

import pytest

from app import flow, portfolio, sources


# --------------------------------------------------------------- 造数据

def _mk_series(level_from: float, n: int = 60, step: float = 0.004,
               phase: float = 0.0, noise: float = 0.0008, seed: int = 1):
    """造一条{n:}天的序列：日期连续、有共同周期 + 各自噪音。

    为什么要 noise 与 phase：**恒定涨幅的序列方差为 0，相关系数无定义** ——
    全用"每天涨 0.4%"造数，算出来的相关性是一堆舍入噪声，用例会红得莫名其妙。
    phase 相同 = 同涨同跌（相关性高），phase 差得远 = 各走各的。
    """
    import math

    from datetime import date, timedelta
    d0 = date(2026, 9, 1)
    out = {}
    v = level_from
    rnd = seed
    for i in range(n):
        rnd = (rnd * 1103515245 + 12345) % 2 ** 31
        e = (rnd / 2 ** 31 - 0.5) * 2 * noise
        v *= 1 + step + 0.006 * math.sin(i / 4.0 + phase) + e
        out[(d0 + timedelta(days=i)).isoformat()] = round(v, 6)
    return out


@pytest.fixture()
def fake_market(monkeypatch):
    """拦掉全部出网：股票走日K、场外基金走净值、行业走批量元数据。"""
    plan = {
        # 两只白酒同相位 → 同涨同跌；ETF 与场外基金各自相位 → 相关性低
        "600519": _mk_series(1500.0, 80, 0.004, phase=0.7),
        "000858": _mk_series(120.0, 80, 0.004, phase=0.7),
        "510300": _mk_series(3.9, 80, 0.002, phase=2.4),
        "000001": _mk_series(1.03, 80, 0.001, phase=4.2),
    }
    calls = {"n": 0}

    def fake_series(code, market, kind, days=150):
        calls["n"] += 1
        if code == "999999":
            raise sources.SourceError("eastmoney", "该代码不存在")
        lv = plan[code]
        return {"name": {"600519": "贵州茅台", "000858": "五粮液",
                         "510300": "沪深300ETF", "000001": "华夏成长混合"}[code],
                "kind": kind, "level": lv, "latest": lv[max(lv)],
                "latest_date": max(lv), "source": "eastmoney",
                "industry": {"600519": "白酒Ⅱ", "000858": "白酒Ⅱ"}.get(code)}

    monkeypatch.setattr(portfolio, "_series_for", fake_series)
    monkeypatch.setattr(sources, "fetch_meta_batch", lambda items: {})
    # 🔴 基准也要拦：`_benchmark` 直接调 `sources.fetch_kline_daily`，
    # 不拦就会在单测里打真网 —— 用例时快时慢、时红时绿，还会被限流带崩。
    bench = _mk_series(3600.0, 90, 0.001, phase=1.1)

    def fake_kline(code, market, limit=500):
        return ([sources.KlineRow(date=d, open=None, close=v, high=None, low=None,
                                  volume=None, amount=None)
                 for d, v in sorted(bench.items())], "eastmoney")

    monkeypatch.setattr(sources, "fetch_kline_daily", fake_kline)
    return calls


HOLDINGS = [
    {"code": "600519", "market": "sh", "kind": "stock", "shares": 100, "cost": 1400},
    {"code": "000858", "market": "sz", "kind": "stock", "shares": 500, "cost": 130},
    {"code": "510300", "market": "sh", "kind": "etf", "shares": 20000, "cost": 4.0},
    {"code": "000001", "market": "of", "kind": "fund_otc", "shares": 10000, "cost": 1.0},
]


# --------------------------------------------------------------- 组合

def test_mixed_holdings_all_priced(fake_market):
    """股票 + 场内 ETF + 场外基金必须能在同一个组合里统一计算。"""
    r = portfolio.evaluate(HOLDINGS)
    assert r["priced_count"] == 4 and r["unpriced_count"] == 0
    assert r["total_value"] > 0
    assert all(p["market_value"] for p in r["positions"])
    # 权重合计 = 1（浮点容差）
    assert sum(p["weight"] for p in r["positions"]) == pytest.approx(1.0)


def test_unpriced_holding_is_kept_and_named(fake_market):
    """🔴 取不到价的标的**留下来**并标 priced=False —— 丢一只会让总市值凭空少一块，
    用户会以为平台算错。同时必须在 warnings 里点名。"""
    holdings = HOLDINGS + [{"code": "999999", "market": "sh", "kind": "stock",
                            "shares": 1000, "cost": 10}]
    r = portfolio.evaluate(holdings)
    assert r["priced_count"] == 4 and r["unpriced_count"] == 1
    bad = next(p for p in r["positions"] if p["code"] == "999999")
    assert bad["priced"] is False
    assert bad["market_value"] is None
    assert bad["price"] is None
    # 前端遍历会读 weight，字段必须在（值为 None），否则 KeyError 直接白屏
    assert "weight" in bad and bad["weight"] is None
    assert any("999999" in w for w in r["warnings"])


def test_series_fetched_once_per_holding(fake_market):
    """每只标的只取一次数 —— 组合风险那张图要复用同一份序列。
    再拉一遍会慢一倍、把限流中的源打得更狠，还可能两次结果不一致。"""
    portfolio.evaluate(HOLDINGS)
    assert fake_market["n"] == len(HOLDINGS)


def test_industry_exposure_buckets(fake_market):
    """行业暴露：股票按行业，基金按类别单独成桶（不能都塞进"未知"）。"""
    r = portfolio.evaluate(HOLDINGS)
    names = {b["name"] for b in r["industry"]}
    assert {"白酒Ⅱ", "场内基金", "场外基金"} <= names
    assert sum(b["weight"] for b in r["industry"]) == pytest.approx(1.0)


def test_top5_alert_not_fired_for_small_portfolio(fake_market):
    """3 只的组合"前 5 大占 100%"是恒等式，报出来是噪音 —— 会让用户对告警脱敏。"""
    r = portfolio.evaluate(HOLDINGS[:3])
    assert not any("前 5 大" in a for a in r["concentration"]["alerts"])


def test_top5_alert_fires_when_more_than_five(fake_market, monkeypatch):
    """持仓 > 5 只且前 5 大确实超 70% 时才报。"""
    # 复用同一份序列造 7 只，权重靠份额拉开
    base = _mk_series(10.0, 80, 0.003)
    monkeypatch.setattr(portfolio, "_series_for",
                        lambda code, market, kind, days=150: {
                            "name": code, "kind": kind, "level": base,
                            "latest": base[max(base)], "latest_date": max(base),
                            "source": "eastmoney", "industry": "测试行业"})
    holdings = [{"code": f"60{i:04d}", "market": "sh", "kind": "stock",
                 "shares": 100 if i else 100000, "cost": 10} for i in range(7)]
    r = portfolio.evaluate(holdings)
    assert r["priced_count"] == 7
    assert any("前 5 大" in a for a in r["concentration"]["alerts"])


def test_concentration_uses_hhi(fake_market):
    r = portfolio.evaluate(HOLDINGS)
    c = r["concentration"]
    assert c["hhi"] is not None and 0 < c["hhi"] <= 1
    assert c["grade"] in ("分散", "偏集中", "高度集中")
    assert c["max_weight"] == pytest.approx(max(p["weight"] for p in r["positions"]))


def test_curve_and_correlation_present(fake_market):
    r = portfolio.evaluate(HOLDINGS)
    assert len(r["curve"]) > 30
    corr = r["correlation"]
    keys = corr["keys"]
    assert len(corr["matrix"]) == 4 == len(keys)
    for i in range(4):
        assert corr["matrix"][i][i] == 1.0        # 对角恒为 1

    def at(a, b):
        return corr["matrix"][keys.index(a)][keys.index(b)]

    # 两只白酒同相位 → 高相关；ETF 与它们不同相位 → 低相关
    assert at("sh600519", "sz000858") > 0.9
    assert abs(at("sh600519", "sh510300")) < 0.8


def test_empty_portfolio_returns_full_shape():
    """空组合必须回**完整骨架**，不能只回一个空壳。

    血证（2026-12-06）：这里原先空分支只给 `{}`，前端按有仓的形状去读
    `curve.map` / `concentration.alerts` ⇒ TypeError ⇒ 整页被错误边界接住，
    用户第一次打开「我的组合」看到的就是"这块界面渲染失败了"，
    而真实原因只是"还没有持仓"。空是正常状态，不是异常状态。
    """
    r = portfolio.evaluate([])
    assert r["positions"] == []
    assert r["warnings"] and "组合为空" in r["warnings"][0]
    for key in ("positions", "curve", "attribution", "industry"):
        assert r[key] == [], key
    assert r["total_value"] == 0.0 and r["total_cost"] == 0.0
    # 有仓才有的比率，空组合必须是 None —— 不是 0，0 会被读成"保本"
    assert r["pnl"] is None and r["pnl_pct"] is None
    assert r["concentration"]["alerts"] == []
    assert r["correlation"]["keys"] == []
    assert r["correlation"]["matrix"] == []
    assert r["correlation"]["high_pairs"] == []
    assert r["metrics"]["samples"] == 0
    assert r["metrics"]["annual_return"] is None
    # 基准必须显式给 None：少这个键，前端可能把 undefined 当成
    # "基准为空数组"去画一条 0 线，那比不显示更糟
    assert "benchmark" in r and r["benchmark"] is None


# --------------------------------------------------------------- 基准对比

def test_benchmark_starts_at_one_and_excess_is_consistent(fake_market):
    """基准与组合**同起点 1.0**，超额 = 组合区间收益 − 基准区间收益。

    这条是"我跑赢市场了吗"这个问题的算术底座：起点不一致（比如基准用
    首日收盘直接画、组合归一到 1.0）会让超额永远算错，而且看起来很正常。
    """
    r = portfolio.evaluate(HOLDINGS)
    b = r["benchmark"]
    assert b["code"] == "sh000300"
    assert "error" not in b
    assert b["curve"][0]["value"] == pytest.approx(1.0)
    assert b["curve"][-1]["value"] - 1 == pytest.approx(b["return"], abs=1e-5)
    assert b["excess"] == pytest.approx(b["portfolio_return"] - b["return"], abs=1e-6)
    # 两条线的日期轴必须对齐，否则前端按下标叠图会错位
    assert [p["date"] for p in b["curve"]] == [c["date"] for c in r["curve"]]


def test_benchmark_forward_fills_missing_days(monkeypatch):
    """基准缺某天 ⇒ **前值结转**。不能插值，更不能补 0。

    补 0 的后果不是报错，而是基准曲线里突然砸出一根 -100% 的坑，
    用户会看到"沪深300 当天归零"。
    """
    rows = [sources.KlineRow(date=d, open=None, close=c, high=None, low=None,
                             volume=None, amount=None)
            for d, c in (("2026-01-05", 100.0), ("2026-01-07", 110.0))]
    monkeypatch.setattr(sources, "fetch_kline_daily", lambda *a, **k: (rows, "eastmoney"))
    curve = [{"date": d, "value": 1.0}
             for d in ("2026-01-05", "2026-01-06", "2026-01-07")]
    b = portfolio._benchmark(curve)
    assert [p["value"] for p in b["curve"]] == pytest.approx([1.0, 1.0, 1.1])


def test_benchmark_failure_is_explicit_not_flat_line(monkeypatch):
    """基准取不到 ⇒ 只回 `error`，**不给 curve**。

    给一条空/平的 curve，前端会画出"基准一动不动"，用户会得出
    "市场没涨，是我自己的问题"这种完全错误的结论。
    """
    def boom(*_a, **_k):
        raise sources.SourceError("eastmoney", "三家日K全挂")
    monkeypatch.setattr(sources, "fetch_kline_daily", boom)
    b = portfolio._benchmark([{"date": "2026-01-05", "value": 1.0},
                              {"date": "2026-01-06", "value": 1.01}])
    assert b.get("error") and "curve" not in b
    assert b["code"] == "sh000300"       # 名字仍要给出，界面才知道缺的是谁


def test_zero_shares_skipped_with_warning(fake_market):
    r = portfolio.evaluate(HOLDINGS + [
        {"code": "600519", "market": "sh", "kind": "stock", "shares": 0, "cost": 1400}])
    assert any("份额为 0" in w for w in r["warnings"])
    assert r["priced_count"] == 4


def test_pnl_math():
    """盈亏口径：市值 − 成本，收益率用成本做分母（不是市值）。"""
    from datetime import date
    lv = {"2026-09-01": 11.0}
    import app.portfolio as P
    s = {"name": "X", "kind": "stock", "level": lv, "latest": 11.0,
         "latest_date": date(2026, 9, 1).isoformat(), "source": "t", "industry": None}
    orig = P._series_for
    try:
        P._series_for = lambda *a, **k: s
        r = P.evaluate([{"code": "600000", "market": "sh", "kind": "stock",
                         "shares": 100, "cost": 10}])
        p = r["positions"][0]
        assert p["market_value"] == pytest.approx(1100)
        assert p["cost_basis"] == pytest.approx(1000)
        assert p["pnl"] == pytest.approx(100)
        assert p["pnl_pct"] == pytest.approx(0.10)
    finally:
        P._series_for = orig


# --------------------------------------------------------------- 资金面

def test_northbound_zero_is_not_pending_when_quota_moved(monkeypatch):
    """额度已经动了、但净额恰好为 0 —— 这是真实的"零净流入"，不是未更新。"""
    monkeypatch.setattr(sources, "_get_json", lambda *a, **k: {"data": {
        "hk2sh": {"dayNetAmtIn": 0, "dayAmtRemain": 4000000,
                  "dayAmtThreshold": 5200000, "status": 2, "date2": "2026-12-04"},
        "hk2sz": {"dayNetAmtIn": 120000, "dayAmtRemain": 5000000,
                  "dayAmtThreshold": 5200000, "status": 2, "date2": "2026-12-04"},
        "sh2hk": {}, "sz2hk": {},
    }})
    out = flow.northbound()
    sh = next(r for r in out["rows"] if r["key"] == "hk2sh")
    assert sh["pending"] is False and sh["net_in"] == 0
    assert out["north_total"] == pytest.approx(120000)


def test_northbound_status3_is_pending_and_net_is_none(monkeypatch):
    """🔴 休市/未开盘：源回 net=0 且 status=3 —— 那不是"零流入"，
    是"今天没有数据"。混为一谈会让用户以为外资今天没动作。

    ⚠️ 造数据时刻意让 `dayAmtRemain` **既不为 0 也不等于额度**（=2600000）：
    否则 pending 会被另外两条判据兜住，`status == 3` 这一条就成了摆设 ——
    变异测试会立刻暴露"用例没咬住它"（M8 第一版就是这样漏的）。
    """
    monkeypatch.setattr(sources, "_get_json", lambda *a, **k: {"data": {
        "hk2sh": {"dayNetAmtIn": 0, "dayAmtRemain": 2600000,
                  "dayAmtThreshold": 5200000, "status": 3, "date2": "2026-12-05"},
        "hk2sz": {"dayNetAmtIn": 0, "dayAmtRemain": 1500000,
                  "dayAmtThreshold": 5200000, "status": 3, "date2": "2026-12-05"},
        "sh2hk": {}, "sz2hk": {},
    }})
    out = flow.northbound()
    for r in out["rows"][:2]:
        assert r["pending"] is True
        assert r["net_in"] is None        # 不是 0
    assert out["north_total"] is None     # 全部未更新 → 合计也不给数字


def test_billboard_uses_latest_trade_date(monkeypatch):
    """🔴 先取 max(TRADE_DATE) 再排序。直接按净买额排会取回 2015 年的历史极值，
    用户会以为今天机构在扫货。"""
    seen = {}

    def fake_dc(report, filter_=None, size=30, sort=None, order=-1):
        seen["filter"] = filter_
        if filter_ is None:
            return [{"TRADE_DATE": "2026-12-04T00:00:00"}]
        # 该日内的行：故意给一行"净买额极大"的，确保返的是当日而非历史
        return [{"TRADE_DATE": "2026-12-04T00:00:00", "SECURITY_CODE": "000158",
                 "SECURITY_NAME_ABBR": "常山北明", "BILLBOARD_NET_AMT": 533000000,
                 "CLOSE_PRICE": 12.0, "CHANGE_RATE": 9.98,
                 "EXPLANATION": "日涨幅偏离值达7%", "EXPLAIN": "1家机构买入"}]

    monkeypatch.setattr(flow, "_dc_get", fake_dc)
    out = flow.billboard(limit=1)
    assert out["date"] == "2026-12-04"
    assert "2026-12-04" in seen["filter"]      # 第二次查询必须带当日过滤
    assert out["rows"][0]["net_buy"] == pytest.approx(533000000)
    assert out["rows"][0]["institution"] is True


def test_billboard_no_date_returns_empty_not_history(monkeypatch):
    """取不到最近交易日就返回空 + 说明，不许拿历史数据顶上。"""
    monkeypatch.setattr(flow, "_dc_get", lambda *a, **k: [])
    out = flow.billboard()
    assert out["rows"] == [] and out["date"] is None
    assert "不展示历史数据" in out["note"]
