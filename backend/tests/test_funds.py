"""基金口径 —— 这里错一个字段，用户就会把一只 6 倍基当成垃圾卖掉。

最重要的一条：**长期业绩必须用复权净值**。源方 `y` 是单位净值，把历次分红
扣掉了；用它算收益，华夏成长 25 年会被显示成 +3%。
"""
from __future__ import annotations

import pytest

from app import funds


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
