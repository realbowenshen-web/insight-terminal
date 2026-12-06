"""期权链：三个字段三种定点位数、认购认沽两个请求、按月分组、PCR 口径。

这一轮最贵的坑是「定点位数」：价格 ÷10000、行权价 ÷1000、涨跌幅 ÷100。
用同一个除数，平价认购会显示成 2.19 元（而 50ETF 现价才 2.891），
但远月合约看着又像「只是贵」—— 不报错，只是错。
"""
import pytest

from app import options


def _item(code, name, price, strike, oi=100, vol=10, pct=-1000):
    return {"f2": price, "f3": pct, "f4": -100, "f5": vol, "f12": code,
            "f14": name, "f108": oi, "f161": strike}


def _fake(monkeypatch, calls, puts, spot=2.891):
    def fake_get(url, params, source, **kw):
        spt = params.get("spt")
        diff = calls if spt == "9" else puts
        return {"data": {"diff": {str(i): x for i, x in enumerate(diff)}}}
    monkeypatch.setattr(options, "_get_json", fake_get)
    monkeypatch.setattr("app.sources.fetch_quote",
                        lambda code, market: {"price": spot}, raising=False)


def test_price_strike_and_pct_have_different_scales(monkeypatch):
    """f2 ÷10000、f161 ÷1000、f3 ÷100 —— 三个不同的除数。"""
    _fake(monkeypatch,
          [_item("10000001", "50ETF购12月2898A", 219, 2898, pct=-1095)],
          [_item("10000002", "50ETF沽12月2898A", 482, 2898, pct=669)])
    out = options.option_chain("510050")
    row = out["chain"][0]
    assert row["call"]["price"] == pytest.approx(0.0219)
    assert row["call"]["change_pct"] == pytest.approx(-10.95)
    assert row["call"]["strike"] == pytest.approx(2.898)


def test_calls_and_puts_come_from_two_requests(monkeypatch):
    """认购 `spt=9`、认沽 `spt=10`。只取一个会让 PCR 变成 0。"""
    seen = []

    def fake_get(url, params, source, **kw):
        seen.append(params.get("spt"))
        return {"data": {"diff": {}}}
    monkeypatch.setattr(options, "_get_json", fake_get)
    with pytest.raises(Exception):
        options.option_chain("510050")
    assert sorted(seen) == ["10", "9"]


def test_same_strike_in_two_months_does_not_overwrite(monkeypatch):
    """不同到期月的同价位合约必须各占一行。

    只按行权价分组时，后写的会把先写的覆盖掉 —— 表里行数对、价格是别的月份。
    """
    _fake(monkeypatch, [
        _item("A1", "50ETF购12月2898A", 219, 2898),
        _item("A2", "50ETF购3月2898A", 599, 2898),
    ], [
        _item("B1", "50ETF沽12月2898A", 482, 2898),
        _item("B2", "50ETF沽3月2898A", 500, 2898),
    ])
    out = options.option_chain("510050")
    assert len(out["chain"]) == 2
    months = {r["month"] for r in out["chain"]}
    assert months == {"12月", "3月"}
    dec = next(r for r in out["chain"] if r["month"] == "12月")
    assert dec["call"]["price"] == pytest.approx(0.0219)


def test_pcr_uses_open_interest(monkeypatch):
    """PCR 用持仓量，不用成交量：当天到期的合约会把成交量放大。"""
    _fake(monkeypatch,
          [_item("C1", "50ETF购12月2898A", 219, 2898, oi=800, vol=5000)],
          [_item("P1", "50ETF沽12月2898A", 482, 2898, oi=400, vol=9000)])
    out = options.option_chain("510050")
    assert out["stats"]["pcr_oi"] == pytest.approx(0.5)
    assert out["stats"]["pcr_volume"] == pytest.approx(1.8)


def test_moneyness_follows_spot(monkeypatch):
    """认购：行权价低于现价是实值；认沽相反。"""
    _fake(monkeypatch,
          [_item("C1", "50ETF购12月2603A", 2705, 2603),
           _item("C2", "50ETF购12月2898A", 219, 2898)],
          [_item("P1", "50ETF沽12月2603A", 56, 2603),
           _item("P2", "50ETF沽12月2898A", 482, 2898)])
    out = options.option_chain("510050")
    by = {r["strike"]: r for r in out["chain"]}
    assert by[2.603]["call"]["moneyness"] == "itm"
    assert by[2.603]["put"]["moneyness"] == "otm"
    assert by[2.898]["call"]["moneyness"] == "otm"
    assert by[2.898]["put"]["moneyness"] == "itm"


def test_no_implied_volatility_is_invented(monkeypatch):
    """源方没给 IV 与希腊字母 —— 不许自己反解一个数糊上去。"""
    _fake(monkeypatch, [_item("C1", "50ETF购12月2898A", 219, 2898)], [])
    out = options.option_chain("510050")
    assert "iv" not in out["chain"][0]["call"]
    assert any("未提供隐含波动率" in n for n in out["notes"])


def test_unknown_underlying_is_rejected(monkeypatch):
    _fake(monkeypatch, [], [])
    with pytest.raises(Exception) as ei:
        options.option_chain("600519")
    assert "没有" in str(ei.value)


def test_max_pain_is_computed_on_one_month(monkeypatch):
    """最痛点位只按最近到期月算：把两个月的持仓相加，得出的价位没有意义。"""
    _fake(monkeypatch,
          [_item("C1", "50ETF购12月2800A", 100, 2800, oi=1000),
           _item("C2", "50ETF购3月3000A", 100, 3000, oi=1000)],
          [_item("P1", "50ETF沽12月2800A", 100, 2800, oi=100),
           _item("P2", "50ETF沽3月3000A", 100, 3000, oi=1000)])
    # 把「最近月」钉成 12 月，免得用例随运行日期漂移
    monkeypatch.setattr(options, "_front_month", lambda months: "12月")
    out = options.option_chain("510050")
    # 12 月只有 2800 一档：认购在价内、认沽在价外，买方总内在价值为 0
    assert out["stats"]["max_pain_month"] == "12月"
    assert out["stats"]["max_pain"] == pytest.approx(2.8)


def test_no_zoneinfo_dependency_for_windows():
    """Windows 自带的 Python 没有 IANA 时区库，ZoneInfo('Asia/Shanghai') 会抛
    ZoneInfoNotFoundError —— CI Windows job 真红过一次，导致 Windows 资产没上传。
    A 股固定按北京时间（UTC+8），与 main.py 的 BJ 同一口径，不需要 tzdata。
    """
    import inspect
    src = inspect.getsource(options)
    # 先剥注释与文档字符串：它们必然提到 ZoneInfo（在解释为什么不用），
    # 直接扫全文会把正确说明当成缺陷。
    code_only = "\n".join(
        line for line in src.splitlines()
        if not line.lstrip().startswith("#"))
    assert "ZoneInfo" not in code_only
    assert "zoneinfo" not in code_only
