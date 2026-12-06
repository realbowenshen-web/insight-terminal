"""资金面：个股资金流的**双源**与**字段口径**。

两类缺陷在这里被钉死：
  1. 东财 `push2his/fflow` 整段不可用时，面板不能长期 502 —— 必须有跨厂商兜底；
  2. 字段名/单位必须与前端一致。后端早先回 `xlarge`/`mid`，而 `api.ts` 读
     `super`/`medium` ⇒ 「超大单」「中单」两列恒为 "—"，界面看起来完全正常。
     这是"算出来 ≠ 已渲染"，只能靠断言字段名来防。
"""
from __future__ import annotations

import time as _time

import pytest

from app import flow, sources
from app.sources import SourceError

#: 东财 fflow 的一根真实形状（15 字段）。第 2..6 位依次是
#: 主力/小单/中单/大单/超大单，第 7..11 位是对应净占比。
EM_LINE = ("2026-12-04,2037731817.29,-532145678.10,-410123456.78,"
           "131139302.35,1906379514.94,23.99,-6.27,-4.83,1.55,22.45,"
           "1516.99,2.15")

#: 新浪 `MoneyFlow.ssl_qsfx_zjlrqs` 的真实报文（2026-12-04 实测）。
#: 关键点：返回是**数组**、日期**倒序**、占比与涨跌幅都是**小数**。
SINA_ROWS = [
    {"opendate": "2026-12-04", "trade": "1516.9900", "changeratio": "0.0215421",
     "turnover": "45.1339", "netamount": "2037731817.2900",
     "ratioamount": "0.239943", "r0_net": "1906379514.9400",
     "r0_ratio": "0.22447604", "r0x_ratio": "84.5183",
     "cnt_r0x_ratio": "1", "cate_ra": "0.112728", "cate_na": "2840389751.7600"},
    {"opendate": "2026-12-03", "trade": "1485.0000", "changeratio": "0.00217306",
     "turnover": "23.866", "netamount": "110525340.9600",
     "ratioamount": "0.0250967", "r0_net": "-18081287.0800",
     "r0_ratio": "-0.00410567", "r0x_ratio": "-62.1085",
     "cnt_r0x_ratio": "-1", "cate_ra": "-0.0331687", "cate_na": "-487548471.4400"},
    {"opendate": "2026-12-02", "trade": "1481.7800", "changeratio": "0.000486138",
     "turnover": "31.8606", "netamount": "1228954357.1500",
     "ratioamount": "0.208384", "r0_net": "1206736007.9700",
     "r0_ratio": "0.20461627", "r0x_ratio": "89.8639",
     "cnt_r0x_ratio": "2", "cate_ra": "0.125309", "cate_na": "2758504118.1200"},
]


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """重试退避 0.4/1.6/3.6 秒，用例不该真的等 —— 5 秒白等还会拖垮全量测试。

    同时把东财资金流的**熔断状态**清零：它是模块级全局量，上一条用例把主源
    打成故障后，下一条"主源正常"的用例会直接跳过东财、跑去新浪，
    报出来的红跟被测代码毫无关系。全局状态必须每条用例重置。
    """
    monkeypatch.setattr(_time, "sleep", lambda *_: None)
    monkeypatch.setattr(flow, "_FFLOW_DOWN_UNTIL", 0.0)


def _em_ok(*_a, **_k):
    return {"data": {"klines": [EM_LINE]}}


def _fail(*_a, **_k):
    raise SourceError("eastmoney", "网络失败: RemoteDisconnected")


# ------------------------------------------------------- 主源字段口径

def test_eastmoney_field_names_match_frontend_contract(monkeypatch):
    """🔴 字段名必须是 `super`/`medium`（`src/api.ts` 的 `StockFlow` 就这两个名字）。

    这条用例的真正价值：把实现改回 `xlarge`/`mid` 时它会红。
    否则前端读到的永远是 undefined，"—" 与"确实没有数据"长得一模一样，
    没有任何人会发现问题。
    """
    monkeypatch.setattr(sources, "_get_json", _em_ok)
    r = flow.stock_flow("600519", "sh", 20)["rows"][0]
    for k in ("main", "super", "large", "medium", "small",
              "main_pct", "super_pct", "large_pct", "medium_pct", "small_pct",
              "close", "change_pct"):
        assert k in r, f"缺字段 {k}"
    assert r["super"] == pytest.approx(1906379514.94)
    assert r["medium"] == pytest.approx(-410123456.78)
    assert r["small"] == pytest.approx(-532145678.10)
    assert "xlarge" not in r and "mid" not in r


def test_eastmoney_main_total_skips_none_rows(monkeypatch):
    """累计只加有值的行：源给 null 的日子当 0 加进去就是编数据。"""
    bad = EM_LINE.replace("2037731817.29", "-", 1)      # 主力缺失
    monkeypatch.setattr(sources, "_get_json",
                        lambda *a, **k: {"data": {"klines": [EM_LINE, bad]}})
    out = flow.stock_flow("600519", "sh", 20)
    assert out["days"] == 2
    assert out["main_total"] == pytest.approx(2037731817.29)
    assert out["rows"][1]["main"] is None


# ------------------------------------------------------- 兜底：东财 → 新浪

def test_falls_back_to_sina_when_eastmoney_dead(monkeypatch):
    """东财整段不可用时的行为：**降级但不空手**。"""
    monkeypatch.setattr(sources, "_get_json", _fail)
    monkeypatch.setattr(sources, "_get_json_any", lambda *a, **k: SINA_ROWS)

    out = flow.stock_flow("600519", "sh", 5)

    assert out["source"] == "sina"
    # 必须把"为什么降级"带出来，否则用户会把大/中/小单的 null 当成 0
    assert out["degraded"] and "新浪" in out["degraded"]
    # 源是倒序，平台统一升序：最后一根必须是最新的
    assert [r["date"] for r in out["rows"]] == ["2026-12-02", "2026-12-03", "2026-12-04"]
    last = out["rows"][-1]
    assert last["main"] == pytest.approx(2037731817.29)
    assert last["super"] == pytest.approx(1906379514.94)
    assert last["close"] == pytest.approx(1516.99)
    # 小数 → 百分数（0.0215421 是 2.15%，不是 0.02%）
    assert last["change_pct"] == pytest.approx(2.15421, rel=1e-4)
    assert last["main_pct"] == pytest.approx(23.9943, rel=1e-4)


def test_sina_missing_breakdown_is_none_not_zero(monkeypatch):
    """🔴 新浪不提供大/中/小单 ⇒ 必须是 `None`，**绝不能补 0**。

    补 0 等于宣称"今天大单没动"，那是一个真实但错误的结论，
    比报错更危险 —— 用户会据此判断"主力是超大单单独拉的"。
    """
    monkeypatch.setattr(sources, "_get_json", _fail)
    monkeypatch.setattr(sources, "_get_json_any", lambda *a, **k: SINA_ROWS)
    row = flow.stock_flow("600519", "sh", 5)["rows"][0]
    for k in ("large", "medium", "small", "large_pct", "medium_pct", "small_pct"):
        assert row[k] is None, f"{k} 被补成了 {row[k]!r}"
    assert "null" in flow.stock_flow("600519", "sh", 5)["note"]


def test_both_sources_dead_raises_not_empty(monkeypatch):
    """两个源都废了 ⇒ 抛错。返回 `rows: []` 会让界面显示"今天没有资金流入"。"""
    monkeypatch.setattr(sources, "_get_json", _fail)
    monkeypatch.setattr(sources, "_get_json_any", lambda *a, **k: [])
    with pytest.raises(SourceError) as ei:
        flow.stock_flow("600519", "sh", 5)
    msg = str(ei.value)
    assert "东财" in msg and "新浪" in msg      # 两条路径的原因都要带上


def test_sina_single_object_is_wrapped(monkeypatch):
    """新浪单行时可能回对象而不是数组；不包一层就是"报文结构不符"。"""
    monkeypatch.setattr(sources, "_get_json", _fail)
    monkeypatch.setattr(sources, "_get_json_any", lambda *a, **k: SINA_ROWS[0])
    out = flow.stock_flow("600519", "sh", 5)
    assert out["days"] == 1 and out["rows"][0]["date"] == "2026-12-04"


# ------------------------------------------------------- 熔断：不白等，也不永久放弃

def test_breaker_skips_retry_after_failure_but_expires(monkeypatch):
    """东财刚失败过 ⇒ 下一次**不再重试 3 次**，直接走新浪（省掉约 6 秒）。

    同时必须验证**会过期**：熔断是短 TTL，不是永久放弃主源。
    永久熔断的话，东财恢复后平台会一直用字段更少的兜底源，且没人会发现。
    """
    calls = {"em": 0}

    def em_fail(*_a, **_k):
        calls["em"] += 1
        raise SourceError("eastmoney", "RemoteDisconnected")
    monkeypatch.setattr(sources, "_get_json", em_fail)
    monkeypatch.setattr(sources, "_get_json_any", lambda *a, **k: SINA_ROWS)

    assert flow.stock_flow("600519", "sh", 5)["source"] == "sina"
    assert calls["em"] == 3, "第一次仍应完整重试 3 次"

    # 第二次：熔断生效，一次都不打东财
    out2 = flow.stock_flow("600519", "sh", 5)
    assert out2["source"] == "sina" and calls["em"] == 3
    assert "熔断" in out2["degraded"]

    # 熔断过期后必须重新尝试主源
    monkeypatch.setattr(flow, "_FFLOW_DOWN_UNTIL", 0.0)
    monkeypatch.setattr(sources, "_get_json", _em_ok)
    back = flow.stock_flow("600519", "sh", 5)
    assert back["source"] == "eastmoney"
    assert "degraded" not in back
    # 主源成功后熔断必须清零，否则"上次挂过"会一直压着主源
    assert flow._FFLOW_DOWN_UNTIL == 0.0


# ------------------------------------------------------- 国家队的可验证路径

def test_dc_get_expands_sort_types_per_column(monkeypatch):
    """🔴 两个排序字段只给一个方向 ⇒ datacenter 回「排序字段和顺序数量不一致」。

    这条 bug 让 `major_holders` **整块报废**，而且报错文本是"报表查询失败"，
    看起来像接口没了、源挂了，其实只是 `sortTypes` 少了一个 `-1`。
    参数个数问题永远不要靠读代码发现 —— 只能靠断言发出去的报文。
    """
    seen: dict = {}

    def fake(url, params, source):
        seen.update(params)
        return {"success": True, "result": {"data": []}}

    monkeypatch.setattr(sources, "_get_json", fake)
    flow._dc_get("RPT_X", sort="END_DATE,HOLD_NUM", order=-1)
    assert seen["sortColumns"] == "END_DATE,HOLD_NUM"
    assert seen["sortTypes"] == "-1,-1"


def test_holders_only_latest_period_and_flags_national_team(monkeypatch):
    """只留**最新一期**，并把国家队席位标出来。

    为什么必须只留一期：不筛的话几个季度的记录会混在一张表里按持股数排名，
    用户会以为"汇金这个季度减持了"，其实那是去年的一行。
    """
    rows = [
        {"END_DATE": "2026-09-30", "HOLDER_NAME": "中央汇金投资有限责任公司",
         "HOLD_NUM": 1.2e9, "FREE_HOLDNUM_RATIO": 34.79, "HOLD_NUM_CHANGE": 0,
         "HOLDER_RANK": 1},
        {"END_DATE": "2026-09-30", "HOLDER_NAME": "香港中央结算有限公司",
         "HOLD_NUM": 8.0e8, "FREE_HOLDNUM_RATIO": 24.19, "HOLD_NUM_CHANGE": -1e7,
         "HOLDER_RANK": 2},
        {"END_DATE": "2026-06-30", "HOLDER_NAME": "中央汇金投资有限责任公司",
         "HOLD_NUM": 1.1e9, "FREE_HOLDNUM_RATIO": 33.10, "HOLD_NUM_CHANGE": None,
         "HOLDER_RANK": 1},
    ]
    monkeypatch.setattr(flow, "_dc_get", lambda *a, **k: rows)
    out = flow.major_holders("601398", "sh", 10)
    assert out["end_date"] == "2026-09-30"
    assert len(out["rows"]) == 2                    # 上一期被丢掉
    assert out["rows"][0]["national_team"] == "中央汇金"
    assert out["rows"][1]["national_team"] is None   # 港资不是国家队
    assert out["has_national_team"] is True


def test_holders_without_national_team_says_false_not_error(monkeypatch):
    """没有国家队席位 = `has_national_team: False`（一个结论），不是"取不到"。"""
    rows = [{"END_DATE": "2026-09-30", "HOLDER_NAME": "某某集团",
             "HOLD_NUM": 1e8, "FREE_HOLDNUM_RATIO": 54.5,
             "HOLD_NUM_CHANGE": None, "HOLDER_RANK": 1}]
    monkeypatch.setattr(flow, "_dc_get", lambda *a, **k: rows)
    out = flow.major_holders("600519", "sh", 10)
    assert out["has_national_team"] is False
    assert out["rows"][0]["national_team"] is None


# ------------------------------------------------------- 北向：0 与未更新
def test_northbound_status3_is_pending(monkeypatch):
    """`status==3` = 休市/未开盘。`net` 回 0.0 不是"净流入 0"。"""
    monkeypatch.setattr(sources, "_get_json", lambda *a, **k: {"data": {
        "hk2sh": {"dayNetAmtIn": 0.0, "dayAmtRemain": 5190000,
                  "dayAmtThreshold": 5200000, "status": 3, "date2": "2026-12-06"},
        "hk2sz": {"dayNetAmtIn": 12345.0, "dayAmtRemain": 5000000,
                  "dayAmtThreshold": 5200000, "status": 2, "date2": "2026-12-05"},
    }})
    out = flow.northbound()
    sh = next(r for r in out["rows"] if r["key"] == "hk2sh")
    sz = next(r for r in out["rows"] if r["key"] == "hk2sz")
    assert sh["pending"] is True and sh["net_in"] is None
    assert sz["pending"] is False and sz["net_in"] == pytest.approx(12345.0)
    # 只有深股通有值时，合计不能悄悄变成 0
    assert out["north_total"] == pytest.approx(12345.0)
