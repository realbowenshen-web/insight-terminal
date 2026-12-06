"""财报取数的守卫：口径、兜底、翻页、缺失。

守的是四类"不崩但会读错"的洞：

1. **百分数再乘 100**：源里 `ROEJQ=24.47` 就是 24.47%，与分析层「收益一律小数」
   的口径相反。多乘一次就是「ROE 2447%」——数字看着很唬人，结论全错。
2. **累计当单季**：三季报的营收是 1-9 月合计。当成单季读，会得出「三季度
   营收腰斩」这种不存在的结论，所以 `period_label` 必须一路带到界面。
3. **单页当全市场**：业绩报表 `pageSize` 硬上限 500。不翻页时"ROE 最高的股票"
   其实只是"代码最小的 500 只里 ROE 最高的"。
4. **拿最新报告期当筛选口径**：4 月 1 日源里已有 3-31 这一期，但只有十几家
   交了季报。用它筛等于把「还没披露」判成「财务不达标」。
"""
from __future__ import annotations

import os
import re
import tempfile

import pytest

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

from app import fundamentals, scanner  # noqa: E402
from app.fundamentals import SourceError  # noqa: E402
from app.scanner import Filter, scan  # noqa: E402


class _Resp:
    def __init__(self, data, status: int = 200):
        self._data = data
        self.status_code = status

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


@pytest.fixture(autouse=True)
def _fresh_cache():
    """模块级缓存必须逐用例清空。

    不清的后果很具体：前一个用例把 2026-09-30 的 600 行塞进缓存，
    后一个用例断言「这次只请求了 2 页」会直接假绿 —— 实际一次都没请求。
    """
    fundamentals.clear_cache()
    yield
    fundamentals.clear_cache()


def _wire(monkeypatch, handler):
    """按 (url, params) 分派的假出网口。返回调用记录，供断言"打了几次、打了谁"。

    `fundamentals` 用 `from .sources import _get_json` 拿到取数函数，而 `_get_json`
    内部按 **sources 模块的全局名** 解析 `_http_get`。所以唯一有效的 patch 点是
    `sources._http_get` —— 打在别处会打空，用例照样"通过"（本项目踩过）。
    """
    import app.sources as sources_mod

    calls: list[tuple[str, dict]] = []

    def fake(url, params=None, **kw):
        p = dict(params or {})
        calls.append((url, p))
        return _Resp(handler(url, p))

    monkeypatch.setattr(sources_mod, "_http_get", fake)
    return calls


# ---------------------------------------------------------------- 夹具

F10_ROW = {
    "SECUCODE": "600519.SH", "SECURITY_CODE": "600519",
    "REPORT_DATE": "2026-09-30 00:00:00", "REPORT_TYPE": "三季报",
    "REPORT_DATE_NAME": "2026三季报", "NOTICE_DATE": "2026-10-31 00:00:00",
    "TOTALOPERATEREVE": 133283652508.95,
    "PARENTNETPROFIT": 64467425981.95,
    "KCFJCXSYJLR": 64324824599.18,
    "TOTALOPERATEREVETZ": 1.817946648268,
    "PARENTNETPROFITTZ": -0.246524447439,
    "KCFJCXSYJLRTZ": -0.55007489361,
    "ROEJQ": 24.47, "ROIC": 23.271982101592,
    "XSMLL": 89.581093798, "XSJLL": 50.9404935478,
    "ZCFZL": 11.9015685357,
    "EPSJB": 51.53, "BPS": 216.949629787912, "MGJYXJJE": 67.242794202432,
    "NCO_NETPROFIT": 1.259930743101,
    "DJD_TOI_YOY": 3.002887537637, "DJD_DPNP_YOY": 3.780531087717,
}

#: 银行：`XSMLL` 源里就是 null —— 该行业没有毛利率口径，不是「取不到」。
BANK_ROW = {
    "REPORT_DATE": "2026-09-30 00:00:00", "REPORT_TYPE": "三季报",
    "REPORT_DATE_NAME": "2026三季报",
    "TOTALOPERATEREVE": 103100000000.0, "PARENTNETPROFIT": 39186000000.0,
    "TOTALOPERATEREVETZ": 2.4158620416, "PARENTNETPROFITTZ": 2.2,
    "ROEJQ": 8.07, "XSMLL": None, "XSJLL": 38.0, "ZCFZL": 90.6473808513,
    "EPSJB": 1.51, "MGJYXJJE": 2.0,
}

DC_ROW = {
    "SECURITY_CODE": "600519", "SECURITY_NAME_ABBR": "贵州茅台",
    "REPORTDATE": "2026-09-30 00:00:00", "DATAYEAR": "2026",
    "DATEMMDD": "三季报", "NOTICE_DATE": "2026-10-31 00:00:00",
    "TOTAL_OPERATE_INCOME": 133283652508.95, "YSTZ": 1.817946648268,
    "PARENT_NETPROFIT": 64467425981.95, "SJLTZ": -0.246524447439,
    "WEIGHTAVG_ROE": 24.47, "XSMLL": 89.581093798,
    "BASIC_EPS": 51.53, "BPS": 216.949629787912, "MGJYXJJE": 67.242794202432,
}


def _f10_only(rows):
    def h(url, p):
        if url == fundamentals.F10_URL:
            return {"data": rows}
        raise AssertionError(f"不该打到 {url}")
    return h


# ---------------------------------------------------------------- 单只

def test_pct_fields_are_not_rescaled(monkeypatch):
    """源里就是百分数，**一次都不能再乘 100**。

    守卫要点：把 `_r4(r.get("ROEJQ"))` 改成 `_r4(...) * 100`，本用例报红（2447.0）。
    """
    _wire(monkeypatch, _f10_only([F10_ROW]))
    fin = fundamentals.fetch_indicators("600519", "sh")
    p = fin["latest"]
    assert p["roe_pct"] == pytest.approx(24.47)
    assert p["revenue_yoy_pct"] == pytest.approx(1.8179, abs=1e-4)
    assert p["net_profit_yoy_pct"] == pytest.approx(-0.2465, abs=1e-4)
    assert p["gross_margin_pct"] == pytest.approx(89.5811, abs=1e-4)
    assert p["debt_ratio_pct"] == pytest.approx(11.9016, abs=1e-4)
    assert p["roe_pct"] < 100          # 乘错 100 倍的第一道闸


def test_period_label_keeps_cumulative_semantics(monkeypatch):
    """报告期标签必须一路带到界面 —— 累计口径全靠它表达。"""
    _wire(monkeypatch, _f10_only([F10_ROW]))
    p = fundamentals.fetch_indicators("600519", "sh")["latest"]
    assert p["period"] == "2026-09-30"
    assert p["period_label"] == "2026三季报"
    assert p["report_type"] == "三季报"
    assert p["notice_date"] == "2026-10-31"
    assert any("累计" in n for n in fundamentals.NOTES)


def test_missing_gross_margin_is_none_not_zero(monkeypatch):
    """银行没有毛利率。null 就是 null —— 补 0 会让它看起来「毛利 0%」，
    从而在任何「毛利率 ≥30%」的筛里被当成劣质公司。"""
    _wire(monkeypatch, _f10_only([BANK_ROW]))
    p = fundamentals.fetch_indicators("000001", "sz")["latest"]
    assert p["gross_margin_pct"] is None
    assert p["roe_pct"] == pytest.approx(8.07)
    assert p["debt_ratio_pct"] == pytest.approx(90.6474, abs=1e-4)


def test_quality_ratios(monkeypatch):
    """扣非/归母、经营现金流/净利，两者都要标注来源。"""
    _wire(monkeypatch, _f10_only([F10_ROW]))
    p = fundamentals.fetch_indicators("600519", "sh")["latest"]
    assert p["profit_quality"] == pytest.approx(0.9978, abs=1e-4)
    assert p["ocf_to_profit"] == pytest.approx(1.2599, abs=1e-4)
    assert p["ocf_to_profit_basis"] == "源口径"


def test_ocf_ratio_falls_back_to_per_share(monkeypatch):
    """源没给 NCO_NETPROFIT 时用「每股现金流 / 每股收益」推算，并标成推算。"""
    row = dict(F10_ROW)
    row.pop("NCO_NETPROFIT")
    _wire(monkeypatch, _f10_only([row]))
    p = fundamentals.fetch_indicators("600519", "sh")["latest"]
    assert p["ocf_to_profit"] == pytest.approx(67.242794202432 / 51.53, abs=1e-4)
    assert p["ocf_to_profit_basis"] == "每股推算"


def test_periods_sorted_newest_first(monkeypatch):
    older = dict(F10_ROW, REPORT_DATE="2026-06-30 00:00:00",
                 REPORT_DATE_NAME="2026中报", REPORT_TYPE="中报")
    _wire(monkeypatch, _f10_only([older, F10_ROW]))     # 乱序喂进去
    rows = fundamentals.fetch_indicators("600519", "sh")["periods"]
    assert [r["period"] for r in rows] == ["2026-09-30", "2026-06-30"]


# ---------------------------------------------------------------- 兜底

def test_falls_back_to_datacenter_and_marks_degraded(monkeypatch):
    """F10 空 → 走业绩报表端点。降级必须能被看见，缺的字段是 None。"""

    def h(url, p):
        if url == fundamentals.F10_URL:
            return {"data": []}                       # 东财按端点拒绝的形态
        return {"result": {"data": [DC_ROW]}, "success": True}

    _wire(monkeypatch, h)
    fin = fundamentals.fetch_indicators("600519", "sh")
    assert fin["source"] == "eastmoney-datacenter"
    assert fin["degraded"] is True
    p = fin["latest"]
    assert p["roe_pct"] == pytest.approx(24.47)
    assert p["debt_ratio_pct"] is None               # 降级源没有
    assert p["net_profit_deduct"] is None
    assert any("降级" in n for n in fin["notes"])


def test_both_mappers_share_one_key_shape():
    """两个端点必须产出**同一套键**。

    否则降级时界面会把「这个字段降级源没有」读成「这个字段取不到」，
    而 `st_direct` 之类的分支还会因为 KeyError 直接 500。
    """
    a = set(fundamentals._from_f10(F10_ROW))
    b = set(fundamentals._from_datacenter(DC_ROW))
    assert a == b == set(fundamentals.PERIOD_KEYS)


def test_both_sources_down_raises_with_both_reasons(monkeypatch):
    def fake(url, params=None, **kw):
        return _Resp(None)                             # 非 JSON ⇒ 源故障

    import app.sources as sources_mod
    monkeypatch.setattr(sources_mod, "_http_get", fake)
    with pytest.raises(SourceError) as ei:
        fundamentals.fetch_indicators("600519", "sh")
    assert "eastmoney" in str(ei.value)


def test_empty_rows_is_a_source_error(monkeypatch):
    """基金/指数没有财报。回空数组会被界面读成「这家公司没出过财报」。"""
    def h(url, p):
        # 两条端点都交白卷：基金就是这个形态
        return {"data": []} if url == fundamentals.F10_URL else {
            "result": {"data": []}, "success": True}

    _wire(monkeypatch, h)
    with pytest.raises(SourceError):
        fundamentals.fetch_indicators("510300", "sh")


# ---------------------------------------------------------------- 全市场

def _perf_rows(n: int) -> list[dict]:
    return [{
        "SECURITY_CODE": f"{600000 + i}", "SECURITY_NAME_ABBR": f"公司{i}",
        "REPORTDATE": "2026-09-30 00:00:00",
        "TOTAL_OPERATE_INCOME": 1e9 + i, "YSTZ": 10.0 + i,
        "PARENT_NETPROFIT": 1e8 + i, "SJLTZ": 5.0 + i,
        "WEIGHTAVG_ROE": 15.0 + i / 10, "XSMLL": 30.0,
    } for i in range(n)]


def _perf_handler(rows, *, max_period="2026-09-30", counts=None):
    """业绩报表的假端点：探测 / 计数 / 翻页三条路径。"""
    allrows = rows

    def h(url, p):
        if p.get("columns") == "REPORTDATE":
            return {"result": {"data": [{"REPORTDATE": f"{max_period} 00:00:00"}]},
                    "success": True}
        if p.get("columns") == "SECURITY_CODE":
            per = re.search(r"REPORTDATE='([^']+)'", p["filter"]).group(1)
            n = (counts or {}).get(per, 0)
            return {"result": {"count": n, "data": []}, "success": True}
        page, size = int(p["pageNumber"]), int(p["pageSize"])
        chunk = allrows[(page - 1) * size: page * size]
        pages = (len(allrows) + size - 1) // size
        return {"result": {"pages": pages, "count": len(allrows), "data": chunk},
                "success": True}
    return h


def test_performance_snapshot_pages_through_all(monkeypatch):
    """600 只 ⇒ 必须翻 2 页。只取第 1 页就是「只看了 500 只」。"""
    calls = _wire(monkeypatch, _perf_handler(_perf_rows(600)))
    perf = fundamentals.fetch_performance_snapshot(period="2026-09-30")
    assert perf["fetched"] == 600
    assert perf["pages_fetched"] == 2
    data_pages = [c for c in calls if c[1].get("pageNumber")]
    assert [c[1]["pageNumber"] for c in data_pages] == [1, 2]


def test_performance_snapshot_caps_page_size_at_500(monkeypatch):
    """`pageSize` 传 1000 源也只回 500 —— 所以必须自己按 500 要。"""
    calls = _wire(monkeypatch, _perf_handler(_perf_rows(10)))
    fundamentals.fetch_performance_snapshot(period="2026-09-30")
    sizes = {c[1]["pageSize"] for c in calls if c[1].get("pageNumber")}
    assert sizes == {fundamentals.PAGE_SIZE} == {500}


def test_performance_snapshot_is_cached(monkeypatch):
    calls = _wire(monkeypatch, _perf_handler(_perf_rows(10)))
    fundamentals.fetch_performance_snapshot(period="2026-09-30")
    n = len(calls)
    fundamentals.fetch_performance_snapshot(period="2026-09-30")
    assert len(calls) == n          # 第二次一次都没出网


def test_pick_period_skips_barely_disclosed_period(monkeypatch):
    """最新一期只有 12 家交卷时必须退到上一期。

    这是「4 月 1 日」的真实形态：源里已有 3-31，但只有十几家公司披露。
    不退档的后果是筛出 12 只，用户以为策略很严。
    """
    _wire(monkeypatch, _perf_handler(
        _perf_rows(1), max_period="2026-12-31",
        counts={"2026-12-31": 12, "2026-09-30": 5800}))
    assert fundamentals.pick_period() == "2026-09-30"


def test_pick_period_keeps_latest_when_fully_disclosed(monkeypatch):
    _wire(monkeypatch, _perf_handler(
        _perf_rows(1), max_period="2026-09-30",
        counts={"2026-09-30": 5800}))
    assert fundamentals.pick_period() == "2026-09-30"


def test_quarter_ends_back_stays_on_quarter_ends():
    """退档只在季度末之间移动 —— 2 月/闰年那些「月末」不是报告期。"""
    assert fundamentals._quarter_ends_back("2026-12-31", 3) == [
        "2026-12-31", "2026-09-30", "2026-06-30", "2026-03-31"]
    assert fundamentals._quarter_ends_back("2027-03-31", 3) == [
        "2027-03-31", "2026-12-31", "2026-09-30", "2026-06-30"]


def test_attach_missing_is_none_not_zero():
    """未披露该期的票一律 None。补 0 会让它「ROE 恰好为零」并混进低估值结果。"""
    rows = [{"code": "600519"}, {"code": "000002"}]
    perf = {"rows": {"600519": {"roe_pct": 24.47, "revenue_yoy_pct": 1.8,
                               "net_profit_yoy_pct": -0.2,
                               "gross_margin_pct": 89.5}}}
    hit = fundamentals.attach(rows, perf)
    assert hit == 1
    assert rows[0]["roe_pct"] == pytest.approx(24.47)
    assert rows[1]["roe_pct"] is None
    assert rows[1]["gross_margin_pct"] is None


# ---------------------------------------------------------------- 适用性

@pytest.mark.parametrize("code,market,ok", [
    ("600519", "sh", True),
    ("000001", "sz", True),
    ("920002", "bj", True),
    ("510300", "sh", False),
    ("159915", "sz", False),
    ("000001", "sh", False),        # 上证指数
    ("000001", "of", False),        # 场外基金
])
def test_applicable(code, market, ok):
    assert fundamentals.applicable(code, market)[0] is ok


# ---------------------------------------------------------------- 选股联动

def _rows():
    return [
        {"code": "600519", "name": "贵州茅台", "price": 1500.0, "change_pct": 1.0,
         "main_inflow": 100.0, "volume_ratio": 1.0},
        {"code": "000002", "name": "万科A", "price": 8.0, "change_pct": -1.0,
         "main_inflow": 50.0, "volume_ratio": 2.0},
    ]


def _stub_scan(monkeypatch, perf):
    monkeypatch.setattr(scanner.sources, "fetch_all_a_shares", _rows)
    monkeypatch.setattr(scanner.sources, "fetch_kline_daily",
                        lambda *a, **k: ([], "test"))
    monkeypatch.setattr(scanner.sources, "snapshot_info", lambda: {
        "source": "test", "fetched": 2, "total": 2, "complete": True,
        "missing": 0, "note": None, "age_seconds": 0.0})
    monkeypatch.setattr(fundamentals, "fetch_performance_snapshot", perf)


def test_scan_fails_loudly_when_fundamentals_unavailable(monkeypatch):
    """勾了 ROE≥15 就拿不到财报时**必须报错**。

    静默退回「条件未生效」会让用户收到全市场 —— 那是把源故障说成
    「今天合格的很多」，比一个明确的 502 更有害。
    """
    def boom():
        raise SourceError("eastmoney", "down")

    _stub_scan(monkeypatch, boom)
    with pytest.raises(SourceError):
        scan(Filter(min_roe=15), confirm_patterns=False)


def test_scan_notes_coverage_and_missing(monkeypatch):
    _stub_scan(monkeypatch, lambda: {
        "period": "2026-09-30", "fetched": 1, "total": 1, "pages": 1,
        "pages_fetched": 1, "truncated": False,
        "rows": {"600519": {"roe_pct": 24.47, "revenue_yoy_pct": 1.8,
                            "net_profit_yoy_pct": -0.2,
                            "gross_margin_pct": 89.5}}})
    r = scan(Filter(min_roe=15), confirm_patterns=False, max_candidates=5)
    notes = "".join(r["diagnostics"]["skipped_conditions"])
    assert "2026-09-30" in notes
    assert "1 只未披露" in notes
    assert r["matched_snapshot"] == 1
    assert [x["code"] for x in r["results"]] == ["600519"]
    assert r["results"][0]["detail"]["roe_pct"] == pytest.approx(24.47)


def test_scan_does_not_fetch_fundamentals_when_unused(monkeypatch):
    """没有基本面条件就不许去打那 12 页 —— 那是白白多等 2 秒。"""
    def boom():
        raise AssertionError("不该取财报")

    _stub_scan(monkeypatch, boom)
    r = scan(Filter(max_pe=30), confirm_patterns=False, max_candidates=5)
    assert r["cost_ms"]["fundamentals"] == 0


# ------------------------------------------------------------ 业绩预告 / 快报

_F_ROW = {
    "REPORT_DATE": "2024-12-31 00:00:00", "NOTICE_DATE": "2025-01-03 00:00:00",
    "PREDICT_TYPE": "略增", "PREDICT_FINANCE": "营业收入",
    "PREDICT_AMT_LOWER": 173800000000.0, "PREDICT_AMT_UPPER": 173800000000.0,
    "ADD_AMP_LOWER": 15.44, "ADD_AMP_UPPER": 15.44,
    "PREYEAR_SAME_PERIOD": 147693604994.14,
    "PREDICT_CONTENT": "预计2024年1-12月营业收入约:17,380,000万元",
    "CHANGE_REASON_EXPLAIN": None, "IS_LATEST": "T",
}

_E_ROW = {
    "REPORT_DATE": "2024-12-31 00:00:00", "NOTICE_DATE": "2025-02-28 00:00:00",
    "TOTAL_OPERATE_INCOME": 174100000000.0, "YSTZ": 15.66,
    "PARENT_NETPROFIT": 86200000000.0, "JLRTBZCL": 15.38,
    "BASIC_EPS": 68.64, "PARENT_BVPS": 216.0, "WEIGHTAVG_ROE": 34.5,
    "DJDYSHZ": 12.0, "DJDJLHZ": 11.0,
}


def test_forecast_keeps_percent_as_percent(monkeypatch):
    """预告的同比是百分数（15.44 即 +15.44%），再乘 100 就成 1544%。"""
    monkeypatch.setattr(fundamentals, "_dc_rows",
                        lambda report, code, sort, size: [_F_ROW]
                        if report == fundamentals.FORECAST_REPORT else [])
    out = fundamentals.performance_forecast("600519", "sh")
    f = out["latest_forecast"]
    assert f["yoy_lower_pct"] == pytest.approx(15.44)
    assert f["amount_lower"] == pytest.approx(173800000000.0)
    assert f["bad"] is False
    assert out["expresses"] == []


def test_express_marks_forecast_as_realized(monkeypatch):
    """同一报告期已有快报 ⇒ 预告已被兑现，`express_available` 必须为真。

    不标的话用户会把三个月前的预告当成"即将发生"，而实际值早就公布了。
    """
    monkeypatch.setattr(fundamentals, "_dc_rows",
                        lambda report, code, sort, size:
                        [_F_ROW] if report == fundamentals.FORECAST_REPORT else [_E_ROW])
    out = fundamentals.performance_forecast("600519", "sh")
    assert out["latest_forecast"]["express_available"] is True
    assert out["latest_express"]["net_profit"] == pytest.approx(86200000000.0)


def test_one_side_failure_keeps_the_other(monkeypatch):
    """快报端点挂了不能连累预告 —— 两块独立容错，错误如实回传。"""
    def fake(report, code, sort, size):
        if report == fundamentals.EXPRESS_REPORT:
            raise fundamentals.SourceError("eastmoney_datacenter", "HTTP 502")
        return [_F_ROW]

    monkeypatch.setattr(fundamentals, "_dc_rows", fake)
    out = fundamentals.performance_forecast("600519", "sh")
    assert out["forecasts"] and out["expresses"] == []
    assert any("业绩快报" in e for e in out["errors"])


def test_both_sides_failing_is_an_error_not_an_empty_table(monkeypatch):
    """两块都挂时不能回「没有预告也没有快报」—— 那是在编造事实。"""
    def boom(*a, **k):
        raise fundamentals.SourceError("eastmoney_datacenter", "HTTP 502")

    monkeypatch.setattr(fundamentals, "_dc_rows", boom)
    with pytest.raises(fundamentals.SourceError):
        fundamentals.performance_forecast("600519", "sh")


def test_bad_forecast_type_is_marked():
    row = dict(_F_ROW, PREDICT_TYPE="首亏")
    assert fundamentals._forecast_row(row)["bad"] is True
