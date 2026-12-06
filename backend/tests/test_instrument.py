"""统一标的模型：`000001` 三义冲突（沪指 / 平安银行 / 华夏成长）是第一类风险。

这一组用例守的不是"函数能跑"，而是**同一个 6 位代码在不同入口必须落到同一个
标的** —— 搜索、自选、组合、日K缓存、基金页只要有一处判错，用户看到的就是
别人的数据，而且不会报错。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import funds, sources
from app.sources import (KIND_ETF, KIND_FUND_OTC, KIND_LOF, KIND_STOCK,
                         MARKET_OTC, classify_kind, market_of_code,
                         market_of_fund_code, parse_instrument, parse_symbol)


# --------------------------------------------------------------- 市场推断

#: 一张必须与 `parse_symbol` 完全一致的对照表。为什么成对断言：
#: 这两个函数服务于不同调用点（快照行 vs 用户输入），规则一旦分叉，
#: 就会出现"搜索到的是平安银行、点进去是上证指数"这种最难查的错。
CONSISTENCY_CODES = [
    "600519", "601318", "688981",              # 沪市主板 / 科创板
    "000001", "002594", "300750",              # 深市主板 / 中小 / 创业板
    "430047", "830799", "871981", "920000",    # 北交所（92 段是最新一段）
    "510300", "159915", "501032", "161725",    # 场内基金
]


@pytest.mark.parametrize("code", CONSISTENCY_CODES)
def test_market_of_code_matches_parse_symbol(code):
    assert market_of_code(code) == parse_symbol(code)[1]


def test_market_of_code_bj_920_not_sh():
    """920xxx 是北交所，不是上证。这条单独写，因为它是最容易被"9→沪"吃掉的一条。"""
    assert market_of_code("920000") == "bj"
    assert parse_symbol("920000") == ("920000", "bj")


def test_market_of_fund_code_exchange_vs_otc():
    # 场内：按代码段判交易所
    assert market_of_fund_code("510300") == "sh"
    assert market_of_fund_code("588000") == "sh"
    assert market_of_fund_code("159915") == "sz"
    assert market_of_fund_code("161725") == "sz"
    # 场外：没有交易所，必须回 None（不是回 sz 兜底）
    assert market_of_fund_code("000001") is None
    assert market_of_fund_code("110022") is None


def test_fund_code_prefix_rules_cover_all_segments():
    """5 开头是**上海** —— 不能复用 `market_of_code`（那个默认落 sz）。"""
    assert market_of_fund_code("501032") == "sh"      # LOF
    assert market_of_fund_code("512690") == "sh"      # ETF
    assert market_of_fund_code("160632") == "sz"      # 深圳 LOF
    assert market_of_fund_code("184801") == "sz"      # 深圳老封闭式


# --------------------------------------------------------------- 类别

def test_classify_kind_segments():
    assert classify_kind("600519", "sh") == KIND_STOCK
    assert classify_kind("510300", "sh") == KIND_ETF
    assert classify_kind("588000", "sh") == KIND_ETF
    assert classify_kind("501032", "sh") == KIND_LOF
    assert classify_kind("159915", "sz") == KIND_ETF
    assert classify_kind("161725", "sz") == KIND_LOF
    assert classify_kind("000001", MARKET_OTC) == KIND_FUND_OTC


def test_instrument_key_keeps_three_000001_apart():
    """核心不变量：三个 000001 的 key 必须互不相同，否则自选/持仓会互相覆盖。"""
    a = parse_instrument("sh000001")
    b = parse_instrument("sz000001")
    c = parse_instrument("of000001")
    assert {a.key, b.key, c.key} == {"sh000001", "sz000001", "of000001"}
    assert (a.kind, b.kind, c.kind) == ("index", KIND_STOCK, KIND_FUND_OTC)
    assert c.is_fund and not c.is_on_exchange
    assert a.is_on_exchange and not a.is_fund


def test_plain_code_never_defaults_to_otc():
    """纯 6 位代码绝不能默认成场外基金 —— 那会把"平安银行"变成"华夏成长混合"。"""
    assert parse_instrument("000001").market == "sz"
    assert parse_instrument("000001").kind == KIND_STOCK
    with pytest.raises(ValueError):
        parse_instrument("of1")          # 位数不对不猜
    with pytest.raises(ValueError):
        parse_instrument("hk00700")      # 不支持的前缀不猜


def test_instrument_of_fund_uses_single_source_of_truth():
    """名录里混着场内 ETF，必须判成场内；且与 `market_of_fund_code` 同口径。"""
    assert funds.instrument_of_fund("159622") == ("sz", KIND_ETF)
    assert funds.instrument_of_fund("510300") == ("sh", KIND_ETF)
    assert funds.instrument_of_fund("161725") == ("sz", KIND_LOF)
    assert funds.instrument_of_fund("000001") == (MARKET_OTC, KIND_FUND_OTC)


# --------------------------------------------------------------- 名称清洗

def test_clean_name_strips_alignment_spaces():
    """东财用半角空格补齐股票名（实测 000858 回 "五 粮 液"），上屏像排版坏了。"""
    assert sources._clean_name("五 粮 液") == "五粮液"
    assert sources._clean_name(" 贵州茅台 ") == "贵州茅台"
    # 纯英文名里的空格是合法的，不能删
    assert sources._clean_name("ST ARK") == "ST ARK"
    assert sources._clean_name("") is None
    assert sources._clean_name(None) is None


# --------------------------------------------------------------- 名录搜索

@pytest.fixture()
def fake_fund_list(monkeypatch):
    """不去拉 3.5MB 真名录：用 6 条覆盖"完全同名 / 前缀 / 拼音 / 包含"四种命中。"""
    rows = [
        ("000001", "HXCZHH", "华夏成长混合", "混合型-灵活"),
        ("000011", "HXDPJZ", "华夏大盘精选", "混合型-偏股"),
        ("510300", "HS300ETF", "沪深300ETF华泰柏瑞", "指数型-股票"),
        ("159622", "CXYETF", "创新药ETF东财", "指数型-股票"),
        ("001631", "TQHXC", "天弘中证食品饮料", "指数型-股票"),
        ("110022", "YFDXF", "易方达消费行业", "股票型"),
    ]
    monkeypatch.setattr(funds, "fund_list", lambda: rows)
    return rows


def test_search_funds_ranking(fake_fund_list):
    """排序契约：代码完全相同 > 代码前缀 > 名称前缀 > 拼音前缀 > 包含。
    这里只能靠**顺序**断言 —— 排序分不对外暴露，顺序就是唯一可观测面。"""
    hits = funds.search_funds("000001", 5)
    assert hits[0]["code"] == "000001"

    hits = funds.search_funds("华夏", 5)
    assert [h["code"] for h in hits] == ["000001", "000011"]

    hits = funds.search_funds("HXCZHH", 5)
    assert hits[0]["code"] == "000001"

    hits = funds.search_funds("ETF", 10)
    assert {h["code"] for h in hits} >= {"510300", "159622"}
    # 名称前缀命中要排在"仅包含"之前：创新药ETF东财 名字里 ETF 在中间
    assert hits[0]["code"] in ("510300", "159622")


def test_search_funds_returns_exchange_kind(fake_fund_list):
    """搜索结果必须带 kind/market —— 前端据此决定跳基金页还是个股页。"""
    h = next(x for x in funds.search_funds("510300", 3) if x["code"] == "510300")
    assert (h["market"], h["kind"]) == ("sh", KIND_ETF)
    h = next(x for x in funds.search_funds("000001", 3) if x["code"] == "000001")
    assert (h["market"], h["kind"]) == (MARKET_OTC, KIND_FUND_OTC)


@pytest.fixture()
def cache_dir():
    """自己建临时目录，不用 pytest 的 `cache_dir` ——
    本机沙箱里 `pytest-of-<user>` 目录已存在却 mkdir 失败（EEXIST），
    会让用例在 setup 阶段就 error，与代码本身无关。"""
    import tempfile
    return Path(tempfile.mkdtemp(prefix="insight-cache-"))


def test_fund_list_truncated_is_an_error(monkeypatch, cache_dir):
    """名录被截断（< 1000 行）必须报错，不能给半份名录 —— 少了就搜不到基金，
    而"搜不到"在界面上表现为"这只基金不存在"，是最坏的一类静默错误。"""
    class _R:
        status_code = 200
        text = 'var r = [["000001","HX","华夏成长","混合型"]];'

    # 磁盘缓存要先隔离：否则会读到上次真实拉下来的 3 万行缓存，用例假绿
    monkeypatch.setattr(funds, "data_dir", lambda: cache_dir)
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _R())
    monkeypatch.setattr(funds, "_FUND_LIST", None)
    monkeypatch.setattr(funds, "_FUND_LIST_AT", 0.0)
    with pytest.raises(sources.SourceError):
        funds.fund_list()
    assert not (cache_dir / "fund_list.json").exists()   # 截断的名录不许落盘


def test_fund_list_good_payload_cached_to_disk(monkeypatch, cache_dir):
    """正常报文：2000 行能解析、能落盘、二次调用不重复出网。"""
    rows = [[f"{i:06d}", f"P{i}", f"测试基金{i}", "混合型"] for i in range(2000)]
    js = "var r = [" + ",".join(
        "[" + ",".join(f'"{c}"' for c in row) + "]" for row in rows) + "];"

    class _R:
        status_code = 200
        text = js

    calls = {"n": 0}

    def fake_get(*a, **k):
        calls["n"] += 1
        return _R()

    monkeypatch.setattr(funds, "data_dir", lambda: cache_dir)
    monkeypatch.setattr(sources, "_http_get", fake_get)
    monkeypatch.setattr(funds, "_FUND_LIST", None)
    monkeypatch.setattr(funds, "_FUND_LIST_AT", 0.0)

    got = funds.fund_list()
    assert len(got) == 2000 and got[0][0] == "000000"
    assert (cache_dir / "fund_list.json").exists()
    got2 = funds.fund_list()
    assert len(got2) == 2000 and calls["n"] == 1     # 第二次走内存缓存
