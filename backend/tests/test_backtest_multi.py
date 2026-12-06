"""多标的回测守卫：区间对齐、共用参数、错误隔离、排序。

这四件事任何一件坏了，表都照样出数、照样能画曲线，但「哪只标的适合这个策略」
的结论是错的：
1. 各跑各的窗口 ⇒ 排第一的可能只是恰好覆盖了一段单边行情；
2. 逐只调参 ⇒ 比较的不是同一个策略；
3. 一只取不到就整批 502 ⇒ 另外 19 只白跑；
4. 排序用 `or -9` ⇒ 收益恰好 0 的合法值被当缺失排到末尾。
"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.main import app  # noqa: E402


def _rows(n: int = 320, start: str = "2025-01-01", drift: float = 0.006) -> list[tuple]:
    out = []
    price = 100.0
    y, m, d = (int(x) for x in start.split("-"))
    import datetime as dt
    day = dt.date(y, m, d)
    for i in range(n):
        price = max(1.0, price * (1 + (drift if (i // 40) % 2 == 0 else -drift * 0.75)))
        out.append((str(day + dt.timedelta(days=i)),
                    round(price * 0.998, 2), round(price, 2),
                    round(price * 1.012, 2), round(price * 0.988, 2), 1_000_000.0))
    return out


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(
        "INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-bt-multi-"))
    with TestClient(app) as c:
        yield c


REQ = {
    "symbols": ["600519", "000858", "601318"],
    "strategy": "ma_cross",
    "bars": 300,
}


def test_common_window_is_intersection(client, monkeypatch):
    """三只标的上架时间不同：公共区间必须是三者交集（最晚的开始、最早的结束）。"""
    windows = [
        ("2025-01-01", 320),
        ("2025-03-01", 320),
        ("2025-02-01", 320),
    ]
    calls: dict[str, tuple] = {}

    def fake(code, market, refresh=False, want=600):
        start, n = windows[{"600519": 0, "000858": 1, "601318": 2}[code]]
        calls[code] = (start, n)
        return {"rows": _rows(n, start), "source": "eastmoney",
                "fqt": "qfq", "fetched": None, "total": n}

    monkeypatch.setattr(main, "_kline_series", fake)
    r = client.post("/api/backtest/multi", json=REQ)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["aligned"] is True
    assert out["window"]["start"] == max(w[0] for w in windows)  # 2025-03-01
    for row in out["rows"]:
        assert row["range"]["start"] == out["window"]["start"]
        assert row["range"]["end"] == out["window"]["end"]
        assert row["bars"] == len(out["rows"][0]["equity"])


def test_same_params_and_cost_for_all(client, monkeypatch):
    """共用参数与成本：params/config 只有一份，不能逐只改。"""
    def fake(code, market, refresh=False, want=600):
        return {"rows": _rows(), "source": "eastmoney", "fqt": "qfq",
                "fetched": None, "total": 320}

    monkeypatch.setattr(main, "_kline_series", fake)
    r = client.post("/api/backtest/multi", json={**REQ, "params": {"fast": 3}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["params"]["fast"] == 3
    # 用户只给一个参数时，其余必须沿用默认，而不是整包替换成只含 fast 的字典
    assert out["params"]["slow"] == main.STRATEGIES["ma_cross"]["params"]["slow"]
    assert len({row["code"] for row in out["rows"]}) == 3
    # 成本配置只有一份，且来自请求体（不是每只标的各算各的）
    assert out["config"]["initial_cash"] == 100000.0
    assert all("bars" in row for row in out["rows"])


def test_one_bad_symbol_does_not_kill_the_batch(client, monkeypatch):
    """一只标的日K取不到，只记在 errors 里，其余正常返回。"""
    def fake(code, market, refresh=False, want=600):
        if code == "000858":
            raise main.SourceError("eastmoney", "测试：这只取不到")
        return {"rows": _rows(), "source": "eastmoney", "fqt": "qfq",
                "fetched": None, "total": 320}

    monkeypatch.setattr(main, "_kline_series", fake)
    r = client.post("/api/backtest/multi", json=REQ)
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["rows"]) == 2
    assert len(out["errors"]) == 1
    assert out["errors"][0]["symbol"] == "000858"


def test_ranks_by_total_return_desc(client, monkeypatch):
    """按总收益降序；升序会把最差的排到第一行。

    三只标的必须给**不同的行情**：若都用同一段数据，收益完全相同，
    升序降序结果一模一样，这条测试就失去区分力（变异时会假绿）。
    """
    drift = {"600519": 0.010, "000858": 0.003, "601318": -0.005}

    def fake(code, market, refresh=False, want=600):
        return {"rows": _rows(drift=drift[code]), "source": "eastmoney",
                "fqt": "qfq", "fetched": None, "total": 320}

    monkeypatch.setattr(main, "_kline_series", fake)
    r = client.post("/api/backtest/multi", json=REQ)
    assert r.status_code == 200, r.text
    rets = [x["stats"]["total_return"] for x in r.json()["rows"]]
    # 先确保这组数据本身能区分标的，否则下面的排序断言毫无意义
    assert len(set(rets)) > 1, f"三只标的收益相同，测试无区分力：{rets}"
    assert rets == sorted(rets, reverse=True)


def test_all_symbols_fail_is_502(client, monkeypatch):
    """全取不到才是真失败 —— 不能返回一张空表让界面像「没跑过」。"""
    def fake(code, market, refresh=False, want=600):
        raise main.SourceError("eastmoney", "测试：全挂")

    monkeypatch.setattr(main, "_kline_series", fake)
    r = client.post("/api/backtest/multi", json=REQ)
    assert r.status_code == 502


def test_unknown_strategy_is_rejected(client, monkeypatch):
    """未知策略直接 400，不能静默跑成默认策略。"""
    r = client.post("/api/backtest/multi", json={**REQ, "strategy": "not_a_strategy"})
    assert r.status_code == 400
