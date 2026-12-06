"""交易账本：成本结转、TWR 曲线、超卖拦截、两本账隔离。

这个模块最容易出错的地方不是"算不出数"，而是**算出一个看起来合理但错数**：

1. **用 FIFO 结转成本**：同一只票分两次买入后再卖一半，FIFO 与加权平均给出
   两个不同的已实现盈亏。券商对账单用移动加权平均，用 FIFO 会让用户对不上账。
2. **用「总盈亏 / 累计投入」当收益率**：投 1 万赚 10% 后追加 10 万，
   收益率从 10% 掉到 1%，看起来像"越做越差"。必须用 TWR 剔除资金流。
3. **超卖静默放过**：卖出 200 份但只持有 100 份，若不拦就成了负持仓，
   后续市值会算成负数，曲线凭空翻倍。
4. **两本账混算**：模拟盘的高收益会污染实盘胜率。
"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

from app import journal  # noqa: E402
from app.db import connect, migrate  # noqa: E402


@pytest.fixture()
def books(monkeypatch):
    """每个用例一套干净库 + 一套假价格源。

    数据目录用 `mkdtemp` 而不是 `tmp_path`：沙箱里 pytest 的 tmp_path
    会在 `/private/var/folders/.../pytest-of-unknown` 上撞 EEXIST，
    与本模块无关但会把每个用例都变成 ERROR。
    """
    d = tempfile.mkdtemp(prefix="insight-journal-")
    monkeypatch.setenv("INSIGHT_DATA_DIR", d)
    conn = connect()
    try:
        migrate(conn)
    finally:
        conn.close()

    levels_store: dict[str, dict[str, float]] = {}
    latest_store: dict[str, float] = {}

    def fake_series(code, market, kind, days=150):
        key = f"{market}{code}"
        lv = levels_store.get(key)
        if lv is None:
            raise RuntimeError(f"源里没有 {key}")
        return {"name": f"名称{code}", "kind": kind, "level": dict(lv),
                "latest": latest_store.get(key, max(lv.values()) if lv else None),
                "latest_date": max(lv) if lv else None, "source": "fake",
                "industry": None}

    monkeypatch.setattr(journal.portfolio, "_series_for", fake_series)
    monkeypatch.setattr(journal.portfolio, "_benchmark",
                        lambda curve: {"error": "测试不取基准"})
    return levels_store, latest_store


def _prices(store, key, pairs):
    store[key] = dict(pairs)


def _add(book, **kw):
    body = {"book": book, "code": "600519", "side": "buy", "price": 100,
            "shares": 100, "fee": 0, "trade_date": "2026-01-05"}
    body.update(kw)
    return journal.add_trade(body)


# ---------------------------------------------------------------- 成本结转

def test_buy_puts_fee_into_cost(books):
    _add("real", price=10, shares=100, fee=5)
    led = journal.ledger("real")
    p = led["positions"][0]
    assert p["shares"] == 100
    # 1000 + 5 元费用 → 单位成本 10.05，不是 10
    assert p["avg_cost"] == pytest.approx(10.05)


def test_moving_average_cost_not_fifo(books):
    """两次买入后卖一半：已实现盈亏必须按加权平均，不是按第一笔成本。"""
    _add("real", trade_date="2026-01-05", price=10, shares=100, fee=0)
    _add("real", trade_date="2026-01-06", price=20, shares=100, fee=0)
    _add("real", trade_date="2026-01-07", side="sell", price=30, shares=100, fee=0)
    led = journal.ledger("real")
    c = led["closed"][0]
    assert c["avg_cost"] == pytest.approx(15.0)
    # (30 - 15) * 100 = 1500；FIFO 会算成 (30-10)*100 = 2000
    assert c["pnl"] == pytest.approx(1500)
    p = led["positions"][0]
    assert p["shares"] == 100
    assert p["avg_cost"] == pytest.approx(15.0)


def test_sell_fee_reduces_realized_pnl(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=12, shares=100, fee=7)
    led = journal.ledger("real")
    # (1200 - 7) - 1000 = 193
    assert led["closed"][0]["pnl"] == pytest.approx(193)


def test_full_exit_zeroes_position_and_cost(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100)
    led = journal.ledger("real")
    assert led["positions"] == []
    assert led["summary"]["open_cost"] is None or led["summary"]["open_cost"] == 0
    # 清仓后再买，成本要重新从 0 起算，不能残留旧成本
    _add("real", trade_date="2026-02-02", price=50, shares=10)
    led2 = journal.ledger("real")
    assert led2["positions"][0]["avg_cost"] == pytest.approx(50)


def test_hold_days_uses_weighted_build_date(books):
    """持有天数按金额加权的建仓日算，不是"最后一次买入到现在"。"""
    _add("real", trade_date="2026-01-01", price=10, shares=100)
    _add("real", trade_date="2026-01-11", price=10, shares=100)
    _add("real", trade_date="2026-01-21", side="sell", price=10, shares=200)
    led = journal.ledger("real")
    assert led["closed"][0]["hold_days"] == pytest.approx(15.0, abs=1.5)


# ---------------------------------------------------------------- 超卖

def test_oversell_is_rejected_and_says_gap(books):
    _add("real", price=10, shares=100)
    with pytest.raises(journal.JournalError) as ei:
        _add("real", trade_date="2026-01-06", side="sell", price=10, shares=150)
    assert "差 50" in str(ei.value)


def test_oversell_not_stored(books):
    _add("real", price=10, shares=100)
    with pytest.raises(journal.JournalError):
        _add("real", trade_date="2026-01-06", side="sell", price=10, shares=150)
    rows = journal.list_trades("real")
    assert len(rows) == 1        # 被拒的那笔没有入库，不是"部分成交"


def test_backdated_oversell_is_caught_on_replay(books):
    """补记一笔更早的卖出，会让后面那笔卖出变成超卖 —— 要在回放里查出来。"""
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=10, shares=80)
    with pytest.raises(journal.JournalError):
        _add("real", trade_date="2026-01-05", side="sell", price=10, shares=50)


# ---------------------------------------------------------------- TWR

def test_twr_ignores_deposit_size(books):
    """赚 10% 后追加两成本金、当天价格没动：净值应当仍是 +10%，不是 +28%。

    金额刻意选小（约两成仓）：追加十倍那种极端值会撞上"单日 ±50% 按 0 处理"
    的除权保护，两条缺陷恰好互相掩盖，用例就咬不住了。
    """
    store, latest = books
    _prices(store, "sh600519", [
        ("2026-01-05", 10.0), ("2026-01-06", 11.0), ("2026-01-07", 11.0),
    ])
    _add("real", trade_date="2026-01-05", price=10, shares=1000)      # 1 万
    _add("real", trade_date="2026-01-07", price=11, shares=181)       # 追加约 2000
    led = journal.ledger("real")
    curve = {c["date"]: c["value"] for c in led["curve"]}
    assert curve["2026-01-06"] == pytest.approx(1.10, abs=1e-4)
    # 加仓当天价格没动、资金流已剔除 ⇒ 净值保持 1.10
    assert curve["2026-01-07"] == pytest.approx(1.10, abs=1e-3)


def test_twr_first_day_is_flat(books):
    store, latest = books
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-06", 11.0)])
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    led = journal.ledger("real")
    curve = {c["date"]: c["value"] for c in led["curve"]}
    assert curve["2026-01-05"] == pytest.approx(1.0)
    assert curve["2026-01-06"] == pytest.approx(1.1)


def test_missing_price_does_not_drag_market_value_to_zero(books):
    """某只票当天停牌（源里没有那根K线）：沿用前值，不补 0。"""
    store, latest = books
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-07", 12.0)])
    _prices(store, "sz000001", [("2026-01-05", 20.0), ("2026-01-06", 20.0),
                                ("2026-01-07", 20.0)])
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    _add("real", code="000001", trade_date="2026-01-05", price=20, shares=100)
    led = journal.ledger("real")
    curve = {c["date"]: c for c in led["curve"]}
    # 1-06 600519 停牌：市值仍按 10 元算（1000）+ 平安银行 2000 = 3000
    assert curve["2026-01-06"]["market_value"] == pytest.approx(3000)
    # 1-07 复牌涨到 12 ⇒ 3200
    assert curve["2026-01-07"]["market_value"] == pytest.approx(3200)


def test_no_price_at_all_is_reported_not_faked(books):
    store, latest = books
    _add("real", trade_date="2026-01-05", price=10, shares=100)   # 源里查不到这只
    led = journal.ledger("real")
    assert led["failures"], "取不到价格必须在 failures 里点名"
    assert led["positions"][0]["priced"] is False
    assert led["positions"][0]["market_value"] is None


def test_single_day_spike_is_zeroed_and_flagged(books):
    """单日 +100% 不可能出现在 A 股（除权口径错），按 0 处理并记一笔。"""
    store, latest = books
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-06", 25.0)])
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    led = journal.ledger("real")
    assert any("超出" in g["reason"] for g in led["gaps"])
    curve = {c["date"]: c["value"] for c in led["curve"]}
    assert curve["2026-01-06"] == pytest.approx(1.0)


# ---------------------------------------------------------------- 汇总与归因

def test_buy_day_without_kline_does_not_fake_a_drop(books):
    """在源里没有K线的那天补记买入（停牌/节假日），曲线不能凭空暴跌。

    🔴 这是本模块最隐蔽的一个坑：买入带来 +X 的资金流，如果当天取不到价、
    市值按 0 算，公式 r = (MV_t − MV_{t−1} − CF) / MV_{t−1} 会把整笔买入
    记成一次亏损，之后价格出现再"涨回来"，回撤与波动全被污染。
    """
    store, latest = books
    _prices(store, "sh600519", [("2026-01-08", 10.0), ("2026-01-09", 10.5)])
    # 成交日记 2026-01-07，而源里没有 01-07 这根K线
    _add("real", trade_date="2026-01-07", price=10, shares=100, fee=0)
    led = journal.ledger("real")
    curve = {c["date"]: c for c in led["curve"]}
    assert curve["2026-01-07"]["value"] == pytest.approx(1.0)
    # 首日市值必须等于买入金额，不是 0
    assert curve["2026-01-07"]["market_value"] == pytest.approx(1000)
    assert led["metrics"].get("max_drawdown", 0) == pytest.approx(0, abs=1e-6)


def test_total_pnl_pct_denominator_is_gross_buys(books):
    """收益率的分母是累计买入额，不是净投入 —— 否则清仓后收益率会飙到天上。"""
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100)
    led = journal.ledger("real")
    s = led["summary"]
    assert s["gross_buys"] == pytest.approx(1000)
    # 全卖光后净投入是 −100（等于净取回 100）：拿它当分母会算出负收益率
    assert s["invested"] == pytest.approx(-100)
    assert s["total_pnl_pct"] == pytest.approx(0.1)   # 100 / 1000，不是 100 / (−100)


def test_partial_pricing_withholds_total_pnl(books):
    """一半有价一半无价时，总盈亏必须是 null —— 不做"有价的那半之和"。"""
    store, latest = books
    _prices(store, "sh600519", [("2026-01-05", 10.0)])
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    _add("real", code="000001", trade_date="2026-01-05", price=20, shares=100)
    led = journal.ledger("real")
    s = led["summary"]
    assert s["unrealized"] is None
    assert s["total_pnl"] is None
    assert s["total_pnl_pct"] is None
    assert s["realized"] == 0        # 已实现仍然可信，照常给


def test_summary_separates_realized_and_unrealized(books):
    store, latest = books
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-08", 12.0)])
    _add("real", trade_date="2026-01-05", price=10, shares=200)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100)
    led = journal.ledger("real")
    s = led["summary"]
    assert s["realized"] == pytest.approx(100)          # (11-10)*100
    assert s["unrealized"] == pytest.approx(200)        # (12-10)*100
    assert s["total_pnl"] == pytest.approx(300)


def test_profit_factor_none_when_no_losing_trade(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100)
    led = journal.ledger("real")
    # 没有亏损笔 ⇒ 盈亏比是无穷大，不能编个数字上屏
    assert led["summary"]["profit_factor"] is None


def test_by_strategy_keeps_unlabelled(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100,
         strategy="质量成长")
    led = journal.ledger("real")
    tags = {b["strategy"] for b in led["by_strategy"]}
    assert "质量成长" in tags


def test_books_are_isolated(books):
    _add("real", price=10, shares=100)
    _add("paper", price=10, shares=500)
    real = journal.ledger("real")
    paper = journal.ledger("paper")
    assert real["summary"]["trades"] == 1
    assert paper["summary"]["trades"] == 1
    assert paper["positions"][0]["shares"] == 500


def test_empty_book_explains_itself(books):
    led = journal.ledger("real")
    assert led["curve"] == []
    assert "账本为空" in led["note"]


# ---------------------------------------------------------------- 输入校验

@pytest.mark.parametrize("bad,needle", [
    ({"trade_date": "2026/01/05"}, "YYYY-MM-DD"),
    ({"trade_date": "2999-01-05"}, "未来"),
    ({"trade_date": "2026-02-30"}, "真实日期"),
    ({"side": "hold"}, "方向只能是"),
    ({"price": 0}, "大于 0"),
    ({"shares": -1}, "大于 0"),
    ({"fee": -1}, "不能为负数"),
    ({"book": "demo"}, "real"),
])
def test_validation(books, bad, needle):
    body = {"book": "real", "code": "600519", "side": "buy", "price": 100,
            "shares": 100, "fee": 0, "trade_date": "2026-01-05", **bad}
    with pytest.raises(journal.JournalError) as ei:
        journal.add_trade(body)
    assert needle in str(ei.value)


def test_code_prefix_detects_market(books):
    t = journal.normalize_trade({"code": "of000001", "side": "buy", "price": 1,
                                 "shares": 10, "trade_date": "2026-01-05"})
    assert (t["code"], t["market"]) == ("000001", "of")
    assert t["kind"] == "fund_otc"


def test_delete_then_replay_is_consistent(books):
    t = _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-06", side="sell", price=11, shares=100)
    assert journal.delete_trade(t["id"], "real") == 1
    led = journal.ledger("real")
    # 删掉买入后，那笔卖出变成无持仓卖出 ⇒ 必须报出来，而不是变成负持仓
    assert led["problems"]
    assert led["positions"] == []


# ---------------------------------------------------------------- 分红与送转

def test_dividend_counts_as_income_not_cost_reduction(books):
    """现金分红是收益，不是"成本回冲"。

    券商 App 常把分红摊进成本（成本价变低），那只回答"还差多少回本"。
    如果据此把成本减掉再算已实现，用户看到的"赚了多少"会系统性偏小。
    """
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-12", side="dividend", price=0.5, shares=100)
    led = journal.ledger("real")
    s = led["summary"]
    assert s["dividend_income"] == pytest.approx(50)
    assert s["realized"] == pytest.approx(50)
    assert s["realized_trade"] == pytest.approx(0)
    # 成本不动：每股仍是 10
    assert led["positions"][0]["avg_cost"] == pytest.approx(10.0)
    assert led["positions"][0]["dividend"] == pytest.approx(50)


def test_dividend_tax_is_deducted(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-12", side="dividend", price=0.5,
         shares=100, fee=10)
    assert journal.ledger("real")["summary"]["dividend_income"] == pytest.approx(40)


def test_dividend_without_holding_is_rejected(books):
    with pytest.raises(journal.JournalError) as ei:
        _add("real", trade_date="2026-01-12", side="dividend",
             price=0.5, shares=100)
    assert "没有持仓" in str(ei.value)


def test_dividend_shares_cannot_exceed_holding(books):
    _add("real", price=10, shares=100)
    with pytest.raises(journal.JournalError) as ei:
        _add("real", trade_date="2026-01-12", side="dividend",
             price=0.5, shares=300)
    assert "只持有 100" in str(ei.value)


def test_split_increases_shares_and_dilutes_cost(books):
    _add("real", price=10, shares=100)
    _add("real", trade_date="2026-01-12", side="split", price=0, shares=50)
    p = journal.ledger("real")["positions"][0]
    assert p["shares"] == pytest.approx(150)
    # 成本总额 1000 不变 ⇒ 每股 1000/150，不是 1000/100
    assert p["cost_total"] == pytest.approx(1000)
    assert p["avg_cost"] == pytest.approx(1000 / 150, abs=1e-4)


def test_split_rows_do_not_need_a_price(books):
    t = journal.normalize_trade({"code": "600519", "side": "split",
                                 "shares": 50, "trade_date": "2026-01-12"})
    assert t["price"] == 0.0 and t["shares"] == 50


def test_split_keeps_market_value_flat_in_curve(books):
    """除权当天价格腰斩、份额翻倍：市值不变，曲线不能出现一次假暴跌。"""
    store, latest = books
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-06", 10.0),
                                ("2026-01-07", 5.0)])
    latest["sh600519"] = 5.0
    _add("real", trade_date="2026-01-07", side="split", price=0, shares=100)
    led = journal.ledger("real")
    tail = led["curve"][-1]
    assert tail["market_value"] == pytest.approx(1000)
    assert tail["value"] == pytest.approx(1.0, abs=1e-9)
    assert not [g for g in led["gaps"] if "超出" in g["reason"]]


def test_dividend_is_return_not_deposit_in_twr(books):
    """分红当天价格按除息额下跌，TWR 必须把这段跌算成 0，而不是 −5%。

    把分红当成"入金"会让曲线多跌一次；当成"不入账"会让曲线永远少一段收益。
    """
    store, latest = books
    _add("real", trade_date="2026-01-05", price=10, shares=100)
    _prices(store, "sh600519", [("2026-01-05", 10.0), ("2026-01-06", 9.5)])
    latest["sh600519"] = 9.5
    _add("real", trade_date="2026-01-06", side="dividend", price=0.5, shares=100)
    led = journal.ledger("real")
    assert led["curve"][-1]["value"] == pytest.approx(1.0, abs=1e-9)
    assert led["curve"][-1]["cash_flow"] == pytest.approx(-50)


# ---------------------------------------------------------------- 对账单导入

_CSV = """日期,代码,方向,价格,数量,费用,策略,备注
2026-01-05,600519,买入,10,100,5,质量成长,建仓
2026-01-06,600519,买入,20,100,5,,
2026-01-07,600519,卖出,30,100,7,,
2026-01-08,600519,分红,0.5,100,0,,
"""


def test_import_parses_chinese_header_and_keeps_order(books):
    r = journal.import_statement(_CSV, "real")
    assert r["imported"] == 4 and r["failed"] == 0
    led = journal.ledger("real")
    s = led["summary"]
    assert s["buys"] == 2 and s["sells"] == 1 and s["dividends"] == 1
    rest = led["positions"][0]
    assert rest["shares"] == pytest.approx(100)
    # 成本 10*100+5 与 20*100+5 → 加权 15.05；卖 100@30 扣费 7 → (2993 − 1505)
    assert s["realized_trade"] == pytest.approx(1488)
    assert s["dividend_income"] == pytest.approx(50)


def test_import_reports_bad_rows_without_aborting(books):
    csv_text = """日期,代码,方向,价格,数量,费用
2026-01-05,600519,买入,10,100,0
2026-01-06,600519,申购赎回,10,10,0
2026-01-07,600519,买入,abc,10,0
2026-01-08,600519,买入,12,100,0
"""
    r = journal.import_statement(csv_text, "real")
    assert r["imported"] == 2 and r["failed"] == 2
    lines = sorted(e["line"] for e in r["errors"])
    assert lines == [3, 4]
    assert journal.ledger("real")["summary"]["buys"] == 2


def test_import_rejects_oversell_but_keeps_other_rows(books):
    csv_text = """日期,代码,方向,价格,数量,费用
2026-01-05,600519,卖出,10,100,0
2026-01-06,600519,买入,10,100,0
"""
    r = journal.import_statement(csv_text, "real")
    assert r["imported"] == 1 and r["failed"] == 1
    assert "只持有" in r["errors"][0]["reason"] or "没有持仓" in r["errors"][0]["reason"]


def test_import_accepts_tab_separated_and_fixed_order(books):
    """没有表头也认：按 日期,代码,方向,价格,数量,费用 的位置解析。"""
    csv_text = ("2026-01-05\t600519\t买入\t10\t100\t0\n"
                "2026-01-06\t600519\t送转\t0\t50\t0\n")
    r = journal.import_statement(csv_text, "real")
    assert r["imported"] == 2
    # 100 股 + 送转 50 股
    assert journal.ledger("real")["positions"][0]["shares"] == pytest.approx(150)


def test_import_caps_row_count(books):
    lines = ["日期,代码,方向,价格,数量,费用"]
    for i in range(1, 8):
        lines.append(f"2026-01-0{i},600519,买入,10,10,0")
    with pytest.raises(journal.JournalError) as ei:
        journal.import_statement("\n".join(lines), "real", limit=3)
    assert "最多导入 3 行" in str(ei.value)
