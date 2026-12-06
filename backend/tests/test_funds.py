"""基金口径 —— 这里错一个字段，用户就会把一只 6 倍基当成垃圾卖掉。

最重要的一条：**长期业绩必须用复权净值**。源方 `y` 是单位净值，把历次分红
扣掉了；用它算收益，华夏成长 25 年会被显示成 +3%。
"""
from __future__ import annotations

import pytest

from app import funds


@pytest.fixture(autouse=True)
def _clear_fund_caches():
    """模块级缓存跨用例共享，不清会让后面的用例读到前一个用例的池子。"""
    funds.clear_cache()
    yield
    funds.clear_cache()


def _trend(navs, rets):
    """造 netWorthTrend：`x` 是毫秒时间戳（北京零点按 UTC 编码）。"""
    from datetime import date, datetime, timezone
    d0 = date(2020, 1, 2)
    out = []
    for i, (nav, ret) in enumerate(zip(navs, rets)):
        d = date.fromordinal(d0.toordinal() + i)
        ts = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)
        out.append({"x": ts, "y": nav, "equityReturn": ret})
    return out


# --------------------------------------------------------------- 复权净值

def test_adj_compounds_daily_returns_not_unit_nav():
    """🔴 核心血证：单位净值 1.0 → 1.03（+3%），复权净值必须复现 +30%。
    这正是"25 年 6.7 倍被显示成垃圾"的那个错。"""
    navs = [1.0, 1.01, 1.02, 1.03]
    rets = [0.0, 10.0, 10.0, 8.4158]     # 源方按百分数给
    pts = funds._nav_points(_trend(navs, rets))
    assert [p["nav"] for p in pts] == navs
    # 第一根为基准 1.0，之后按日回报累乘
    assert pts[0]["adj"] == pytest.approx(1.0)
    assert pts[1]["adj"] == pytest.approx(1.10)
    assert pts[2]["adj"] == pytest.approx(1.21)
    assert pts[3]["adj"] == pytest.approx(1.21 * 1.084158, rel=1e-6)
    # 复权收益显著高于单位净值收益 —— 差额就是分红再投的部分
    assert pts[-1]["adj"] / pts[0]["adj"] - 1 > pts[-1]["nav"] / pts[0]["nav"] - 1


def test_nav_points_ret_is_decimal_not_percent():
    """源方 `equityReturn` 是百分数（3.2 表示 3.2%），落库必须是小数 0.032。
    不除 100 会让日收益放大 100 倍，波动率与最大回撤全部离谱。"""
    pts = funds._nav_points(_trend([1.0, 1.032], [0.0, 3.2]))
    assert pts[1]["ret"] == pytest.approx(0.032)


def test_metrics_use_adj_basis():
    pts = funds._nav_points(_trend(
        [1.0, 1.01, 1.02, 1.03], [0.0, 10.0, 10.0, 8.4158]))
    m = funds.metrics_from_nav(pts)
    assert m["basis"] == "adj"                       # 口径必须显式回传
    # 用复权算：累计 +31.2%；若用单位净值只有 +3%
    assert m["period"]["since"] == pytest.approx(0.312, abs=0.02)


def test_metrics_fall_back_to_nav_when_adj_missing():
    """场内基金没有 equityReturn 时退回 nav，但 basis 仍标 adj —— 
    这是"数据形状决定的降级"，不是口径造假；界面照常显示。"""
    pts = [{"date": "2026-01-05", "nav": 1.0, "adj": None, "ret": None},
           {"date": "2026-01-06", "nav": 1.1, "adj": None, "ret": None}]
    m = funds.metrics_from_nav(pts)
    assert m["samples"] == 2
    assert m["period"]["since"] == pytest.approx(0.1)


def test_nav_points_sorted_and_dated_beijing():
    """日期按北京时间落地并升序 —— 源方时间戳是 UTC 毫秒，
    不 +8h 会把每天净值记到前一天。"""
    pts = funds._nav_points(_trend([1.0, 1.01], [0.0, 1.0]))
    assert pts[0]["date"] < pts[1]["date"]
    assert pts[0]["date"] == "2020-01-02"


# --------------------------------------------------------------- 排名字段

#: 东财 rankhandler 的**真实 25 字段行**（照 `fetch_rank` 注释里的原始行抄，
#: 只把名字换成 000001）。索引错一位不会报错，只会静默串位 —— 曾经把
#: 「规模」取成「费率」、「成立日」取成「自定义列」。
RANK_LINE = [
    "000001", "华夏成长混合", "HXCZHH", "2026-12-05",   # 0-3
    "1.0300", "3.6000",                                  # 4 单位净值 5 累计净值
    "1.0200", "0.97", "1.03", "0.93", "1.04", "0.95",    # 6 日 7 周 8 月 9 季 10 半年 11 年
    "1.02", "12.34", "56.78", "8.90",                    # 12 两年 13 三年 14 今年 15 成立来
    "2001-12-18",                                        # 16 成立日
    "1", "76.0000",                                      # 17 自定义 18 评分
    "1.50%", "0.15%",                                    # 19 原费率 20 现费率
    "1", "0.15%", "1", "178.64",                         # 21-24（24 = 规模，亿）
]


class _R:
    def __init__(self, text):
        self.text = text
        self.status_code = 200

    def json(self):
        raise ValueError("not json")


def test_rank_field_indexing(monkeypatch):
    """排行 24 字段按索引取，**索引错一位不会报错，只会静默串位**。
    实测曾把 规模 取成费率、把 `1.50%` 直接当数字解析成 None。"""
    body = ('var rankData = {datas:["' + ",".join(RANK_LINE)
            + '"],allRecords:1};')
    monkeypatch.setattr(funds.sources, "_http_get", lambda *a, **k: _R(body))
    rows = funds.fetch_rank("all", "1nzf", "desc", 1, 5)
    r = rows[0]
    assert r["code"] == "000001" and r["name"] == "华夏成长混合"
    # 费率与收益同口径存**小数**（1.50% → 0.015），前端 pctPlain 还原成 "1.50%"；
    # 关键是 `%` 必须先剥掉，否则 float("1.50%") 静默变 None，界面一片 "—"
    assert r["fee_original"] == pytest.approx(0.015)
    assert r["fee_current"] == pytest.approx(0.0015)
    assert r["score"] == pytest.approx(76.0)
    assert r["scale"] == pytest.approx(178.64)           # p[24]，不是 p[23]
    assert r["established"] == "2001-12-18"              # p[16]，不是 p[17]


def test_rank_empty_payload_is_error_not_empty_list(monkeypatch):
    """报文里没有 datas ⇒ 报错。返回空列表会让界面显示"没有基金"，
    而真相是"源挂了"，两种结论天差地别。"""
    monkeypatch.setattr(funds.sources, "_http_get",
                        lambda *a, **k: _R("var rankData = {datas:[],allRecords:0};"))
    with pytest.raises(funds.SourceError):
        funds.fetch_rank("all", "1nzf", "desc", 1, 5)


# --------------------------------------------------------------- 分红反推

def _pt(date, nav, ret, dividend=False):
    return {"date": date, "nav": nav, "adj": nav, "ret": ret, "dividend": dividend}


def test_dividend_inferred_from_nav_gap():
    """源方金额是付费字段，只能反推：前值 ×(1+复权回报) − 当日单位净值。"""
    pts = [_pt("2025-09-19", 1.1000, 0.0),
           _pt("2025-09-22", 1.0900, 0.0, True)]
    d = funds._dividends(pts)
    assert len(d) == 1
    assert d[0]["per_share"] == pytest.approx(0.01, abs=1e-4)
    assert d[0]["kind"] == "cash"


def test_dividend_split_is_not_counted_as_cash():
    """份额折算（1.834 → 0.979）不是分红。当成 0.855 元/份会算出 47% 的股息率。"""
    pts = [_pt("2007-01-10", 1.8340, 0.0),
           _pt("2007-01-11", 0.9790, 0.0, True)]
    d = funds._dividends(pts)
    assert len(d) == 1 and d[0]["kind"] == "split"


def test_dividend_ignores_rows_without_flag():
    """`dividend` 为假的日子即使净值有缺口也不记 —— 那可能是数据修正。"""
    pts = [_pt("2025-01-02", 1.0, 0.0), _pt("2025-01-03", 0.95, 0.0)]
    assert funds._dividends(pts) == []


# --------------------------------------------------------------- 持仓权重

def _jjcc_html(quarters: list[list[tuple[int, str, str, float, str, str]]]) -> str:
    """拼 F10 `jjcc` 报文：每个季度都从序号 1 重新开始。"""
    body = ""
    for q in quarters:
        for rank, code, name, w, share, val in q:
            body += (
                f"<tr><td>{rank}</td><td><a href='//quote.eastmoney.com/{code}.html'>{code}</a></td>"
                f"<td class='tol'><a href='#'>{name}</a></td>"
                f"<td class='tor'>{w}%</td><td class='tor'>{share}</td><td class='tor'>{val}</td></tr>"
            )
    return ("var apidata={ content:\"截止至：<font class='px12'>2026-09-30</font>" + body
            + "\",arryear:[2026],curyear:2026};")


def _fake_f10(html: str, zq: str = "") -> callable:
    def _f(kind, code, extra=""):
        return zq if kind == "zqcc" else html
    return _f


def test_holdings_detail_truncates_at_quarter_reset(monkeypatch):
    """🔴 F10 一次返回最近几个季度，每季度都从序号 1 重新开始。
    不截断会把 30 行拼起来，覆盖率算成 110% —— 界面上像持仓泄漏。"""
    q1 = [(i, f"6000{i:02d}", f"股{i}", 5.0, "10.00", "1000.00") for i in range(1, 11)]
    q2 = [(i, f"0000{i:02d}", f"旧{i}", 9.0, "10.00", "1000.00") for i in range(1, 11)]
    monkeypatch.setattr(funds, "_f10_html", _fake_f10(_jjcc_html([q1, q2])))
    d = funds.holdings_detail("000001")
    assert len(d["stocks"]) == 10
    assert d["coverage"] == pytest.approx(0.50, abs=1e-6)   # 10 只 × 5%，不是 20 只
    assert d["report_date"] == "2026-09-30"


def test_holdings_detail_caps_bonds_at_ten(monkeypatch):
    """债券没有 topline 参数，源方给全季度 31 条，上屏只留前 10。"""
    rows = "".join(
        f"<tr><td>{i}</td><td>0198{i:02d}</td><td class='tol'>债{i}</td>"
        f"<td class='tor'>{i}%</td></tr>" for i in range(1, 32))
    stocks = _jjcc_html([[(1, "600000", "某股", 3.0, "1", "1")]])
    monkeypatch.setattr(funds, "_f10_html", _fake_f10(stocks, rows))
    d = funds.holdings_detail("000001")
    assert len(d["bonds"]) == 10


def test_holdings_detail_bond_failure_does_not_break_stocks(monkeypatch):
    """债券接口坏了不能连累股票持仓 —— 两块独立容错。"""
    def _f(kind, code, extra=""):
        if kind == "zqcc":
            raise funds.SourceError("eastmoney_f10", "HTTP 500")
        return _jjcc_html([[(1, "600000", "某股", 3.0, "1", "1")]])
    monkeypatch.setattr(funds, "_f10_html", _f)
    d = funds.holdings_detail("000001")
    assert len(d["stocks"]) == 1 and d["bonds"] == []


# --------------------------------------------------------------- 4433

def _fake_rank_map(monkeypatch, universe: int = 100):
    """名次表：前 25 名算前 1/4，前 33 名算前 1/3。"""
    calls = {"n": 0}

    def _rm(fund_type, sc):
        calls["n"] += 1
        # 名次表必须覆盖**整个池子**（rank 从 1 到 universe），
        # 只给合格的那一段会让 total 变小、分位算错。
        return {f"{i:06d}": i + 1 for i in range(universe)}

    monkeypatch.setattr(funds, "_rank_map", _rm)
    monkeypatch.setattr(funds, "fetch_rank",
                        lambda *a, **k: [{"code": f"{i:06d}", "name": f"f{i}",
                                          "ret_1y": -i / 1000} for i in range(universe)])
    return calls


def test_screen_4433_requires_all_six_horizons(monkeypatch):
    """六档**全部**命中才算通过。只看一档会筛出一堆不合格的。"""
    calls = _fake_rank_map(monkeypatch)
    out = funds.screen_4433("gp", 100)
    assert calls["n"] == 6                    # 六个时间档各拉一次名次表
    assert out["matched"] == 25               # 取交集后只剩前 1/4
    assert set(out["funnel"]) == {"1y", "2y", "3y", "5y", "6m", "3m"}


def test_screen_4433_sorts_by_one_year_return(monkeypatch):
    _fake_rank_map(monkeypatch)
    out = funds.screen_4433("gp", 100)
    rets = [r["ret_1y"] for r in out["rows"]]
    assert rets == sorted(rets, reverse=True)


def test_screen_4433_reports_universe(monkeypatch):
    """universe 必须是**候选池**大小，不是命中数 ——
    "19 / 1103" 才说明筛得严，"19" 孤零零看着像筛坏了。"""
    _fake_rank_map(monkeypatch, 80)
    out = funds.screen_4433("gp", 100)
    assert out["universe"] == 80 and out["matched"] <= 80


# --------------------------------------------------------------- 定投

def _fake_nav(points):
    return {"key": "of000001", "name": "测试基金", "kind": "fund_otc",
            "market": "of", "nav": {"points": points}, "metrics": {}}


def _flat_nav(n: int, px: float = 1.0, start=(2021, 1, 4)):
    from datetime import date, timedelta
    d = date(*start)
    out = []
    for _ in range(n):
        out.append({"date": d.isoformat(), "nav": px, "adj": px, "ret": 0.0})
        d += timedelta(days=1)
    return out


def test_dca_take_profit_uses_holding_cost(monkeypatch):
    """🔴 止盈的分母必须是**当前持仓成本**。
    用累计投入会让"卖出后现金还留在账上"变成下月一买又超阈值 ——
    实测一年卖出 37 次，年化算出 44%。"""
    # 价格从 1.0 单调涨到 2.0，止盈 20% 只该发生有限次
    pts = []
    from datetime import date, timedelta
    d = date(2021, 1, 1)
    for i in range(400):
        px = 1.0 + i * 0.0025
        pts.append({"date": d.isoformat(), "nav": px, "adj": px, "ret": 0.0})
        d += timedelta(days=1)
    monkeypatch.setattr(funds, "fund_detail", lambda k: _fake_nav(pts))
    out = funds.dca_backtest("of000001", "2021-01-01", "2022-02-01",
                             amount=1000, freq="monthly", take_profit=0.2)
    sells = [r for r in out["records"] if r["action"] == "sell"]
    assert 1 <= len(sells) <= 3, f"止盈次数异常：{len(sells)}"
    assert out["irr"] is not None and -0.5 < out["irr"] < 1.0


def test_dca_irr_is_money_weighted(monkeypatch):
    """价格翻倍的一年里分批投入，IRR 必须显著高于"总收益 / 年数"。
    用简单年化会把定投算得像一次性投入。"""
    from datetime import date, timedelta
    pts = []
    d = date(2021, 1, 1)
    for i in range(366):
        px = 1.0 * (2.0 ** (i / 365))
        pts.append({"date": d.isoformat(), "nav": px, "adj": px, "ret": 0.0})
        d += timedelta(days=1)
    monkeypatch.setattr(funds, "fund_detail", lambda k: _fake_nav(pts))
    out = funds.dca_backtest("of000001", "2021-01-01", "2022-01-01",
                             amount=1000, freq="monthly")
    naive = out["pnl_pct"]            # 总收益（未年化）
    assert out["irr"] > naive * 1.5   # 资金加权后年化明显更高


def test_dca_value_avg_never_sells(monkeypatch):
    """市值定投只补不足，不自动卖出。"""
    monkeypatch.setattr(funds, "fund_detail", lambda k: _fake_nav(_flat_nav(200)))
    out = funds.dca_backtest("of000001", "2021-01-01", "2021-07-19",
                             amount=1000, freq="monthly", mode="value_avg")
    assert all(r["action"] == "buy" for r in out["records"])


def test_dca_rejects_short_window(monkeypatch):
    monkeypatch.setattr(funds, "fund_detail", lambda k: _fake_nav(_flat_nav(3)))
    with pytest.raises(funds.SourceError):
        funds.dca_backtest("of000001", "2021-01-01", "2021-12-31")


def test_xirr_on_single_outflow_then_inflow():
    """一年整，-1000 → +1100，年化 10%。"""
    assert funds._xirr([("2020-01-01", -1000.0), ("2021-01-01", 1100.0)]) == pytest.approx(
        0.10, abs=1e-3)


def test_xirr_returns_none_without_sign_change():
    assert funds._xirr([("2020-01-01", -1000.0), ("2021-01-01", -100.0)]) is None


# --------------------------------------------------------------- 多基金对比

def test_compare_rejects_more_than_five():
    with pytest.raises(funds.SourceError):
        funds.compare_funds(["of000001"] * 6)


def test_compare_needs_common_dates(monkeypatch):
    """各基金成立日不同，必须按共同交易日裁剪 ——
    否则"我 10 年、你 1 年"放在一起比同期收益，短的那只被摊薄。"""
    a = _flat_nav(30, 1.0, (2024, 1, 1))
    b = _flat_nav(20, 1.0, (2024, 1, 6))     # 晚 5 天成立
    for i, p in enumerate(b):
        p["nav"] = p["adj"] = 1.0 + i * 0.01
    def _fd(k):
        return _fake_nav(a if k == "of000001" else b)
    monkeypatch.setattr(funds, "fund_detail", _fd)
    out = funds.compare_funds(["of000001", "of000002"])
    assert out["errors"] == []
    assert len(out["items"][0]["nav"]) == len(out["items"][1]["nav"]) == 20
    assert out["window"]["start"] == b[0]["date"]


# --------------------------------------------------------------- 经理规模解析

def test_manager_size_parses_unit_and_count():
    """源里是 "399.10亿(23只基金)" 这一句话，不是数字。

    直接透传给前端，前端的数值格式化会拿到字符串 → `toFixed` 抛错 →
    整个 React 树卸载 → **用户看到白屏**（实测）。必须在这里拆干净。
    """
    assert funds._manager_size("399.10亿(23只基金)") == (399.1, 23, "399.10亿(23只基金)")


def test_manager_size_handles_wan_unit():
    """"万"要换算成"亿"，否则 12.5 万会被当成 12.5 亿，量级差一万倍。"""
    size, count, _ = funds._manager_size("12.5万")
    assert size == pytest.approx(0.00125)
    assert count is None


def test_manager_size_returns_none_not_zero():
    """解析不出来必须是 null。补 0 会在界面上写成"在管规模 0 亿"，
    等于告诉用户这位经理没管过钱——假数据比缺数据更伤人。"""
    assert funds._manager_size(None) == (None, None, None)
    assert funds._manager_size("") == (None, None, None)
    assert funds._manager_size("abc")[0] is None
    assert funds._manager_size(123)[0] is None
