"""回测横向对比的守卫：共用一次取数、参数合并、排序、错误隔离。

这三件事都属"不崩但结果无意义"：

1. **各跑各的取数**：8 个策略各拉一次日K，既打源又可能拿到不同区间 ——
   表格里排第一的也许只是碰巧赶上了另一段行情。必须**一次取数、一份基准**。
2. **参数整包替换**：用户只给了 `{"fast": 3}`，若拿它替换掉默认参数，
   `ma_cross` 会在 `slow` 上抛 TypeError，而报错信息跟"少给了参数"毫无关系。
3. **排序用 `or`**：收益恰好 0 是合法值，`x or -9` 会把它当缺失排到末尾；
   漏 `reverse=True` 则最差的排最前。
"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.main import app  # noqa: E402


def _rows(n: int = 320) -> list[tuple]:
    """一段有趋势又有回撤的日K，让趋势/均值回归两类策略都能出信号。"""
    out = []
    price = 100.0
    for i in range(n):
        # 每 40 根换一个方向，保证不是单边行情
        drift = 0.008 if (i // 40) % 2 == 0 else -0.006
        price = max(1.0, price * (1 + drift))
        hi = price * 1.012
        lo = price * 0.988
        out.append((f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}",
                    round(price * 0.998, 2), round(price, 2),
                    round(hi, 2), round(lo, 2), 1_000_000.0))
    return out


@pytest.fixture
def client(monkeypatch):
    """每个用例一个独立数据目录。

    TestClient 启动会触发应用的 startup 迁移，若不隔开，本文件的迁移会把
    `test_smoke` 的库建好，让它的「migrate 返回 [1,2,3,4,5]」变成返回 `[]` 而误红。
    """
    monkeypatch.setenv(
        "INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-bt-batch-"))
    with TestClient(app) as c:
        yield c


def _patch_series(monkeypatch, calls: dict):
    def fake(code, market, refresh=False, want=600):
        calls["kline"] = calls.get("kline", 0) + 1
        return {"rows": _rows(), "source": "eastmoney", "fqt": "qfq",
                "fetched": None, "total": len(_rows())}
    monkeypatch.setattr(main, "_kline_series", fake)


def test_batch_fetches_kline_once(client, monkeypatch):
    """8 个策略只许取一次日K —— 两次以上就说明有人在循环里取数。"""
    calls: dict = {}
    _patch_series(monkeypatch, calls)
    r = client.post("/api/backtest/batch", json={"symbol": "600519", "bars": 300})
    assert r.status_code == 200, r.text
    assert calls["kline"] == 1
    assert len(r.json()["strategies"]) == len(main.STRATEGIES)


def test_batch_benchmark_computed_once(client, monkeypatch):
    calls: dict = {}
    _patch_series(monkeypatch, calls)
    n = {"v": 0}

    def fake_bench(bars):
        n["v"] += 1
        return {"buy_hold_return": 0.2, "buy_hold_max_dd": -0.3}

    monkeypatch.setattr(main, "_benchmark", fake_bench)
    r = client.post("/api/backtest/batch", json={"symbol": "600519", "bars": 300})
    assert r.status_code == 200, r.text
    assert n["v"] == 1
    assert r.json()["benchmark"]["buy_hold_return"] == 0.2


def test_batch_sorts_by_total_return_desc(client, monkeypatch):
    """按总收益降序：第一行必须是最好的那只。

    守卫要点：去掉 `reverse=True` 或换成 `x.get(...) or -9`，本用例报红。
    """
    _patch_series(monkeypatch, {})
    r = client.post("/api/backtest/batch", json={"symbol": "600519", "bars": 300})
    rows = [x for x in r.json()["strategies"] if x["stats"]]
    rets = [x["stats"]["total_return"] for x in rows]
    assert rets == sorted(rets, reverse=True)


def test_batch_params_merge_with_defaults(client, monkeypatch):
    """只给 `fast` 时 `slow` 必须仍是默认值 20。"""
    _patch_series(monkeypatch, {})
    r = client.post("/api/backtest/batch", json={
        "symbol": "600519", "bars": 300,
        "strategies": ["ma_cross"], "params": {"ma_cross": {"fast": 3}},
    })
    assert r.status_code == 200, r.text
    row = r.json()["strategies"][0]
    assert row["params"]["fast"] == 3
    assert row["params"]["slow"] == 20


def test_batch_unknown_strategy_is_400(client, monkeypatch):
    _patch_series(monkeypatch, {})
    r = client.post("/api/backtest/batch",
                    json={"symbol": "600519", "strategies": ["nope"]})
    assert r.status_code == 400
    assert "nope" in r.text


def test_batch_rows_share_one_equity_axis(client, monkeypatch):
    """所有行必须同长 —— 曲线按日期下标对齐，长度不齐会整体错位。"""
    _patch_series(monkeypatch, {})
    r = client.post("/api/backtest/batch", json={"symbol": "600519", "bars": 300})
    lens = {len(x["equity"]) for x in r.json()["strategies"] if x["stats"]}
    assert len(lens) == 1
    assert lens.pop() == 300


def test_batch_excess_return_vs_benchmark(client, monkeypatch):
    """超额收益 = 策略总收益 − 买入持有，必须逐行算好，而不是让前端自己减。"""
    _patch_series(monkeypatch, {})
    monkeypatch.setattr(main, "_benchmark", lambda bars: {
        "buy_hold_return": 0.5, "buy_hold_max_dd": -0.2})
    r = client.post("/api/backtest/batch",
                    json={"symbol": "600519", "bars": 300,
                          "strategies": ["ma_cross"]})
    s = r.json()["strategies"][0]["stats"]
    assert s["excess_return"] == pytest.approx(s["total_return"] - 0.5, abs=1e-4)


def test_batch_one_broken_strategy_does_not_kill_the_rest(client, monkeypatch):
    """单个策略抛错时该行带 error，其余行照常返回。"""
    _patch_series(monkeypatch, {})
    real_build = main.build

    def fake_build(key, params=None):
        if key == "macd_cross":
            raise ValueError("boom")
        return real_build(key, params)

    monkeypatch.setattr(main, "build", fake_build)
    r = client.post("/api/backtest/batch", json={
        "symbol": "600519", "bars": 300,
        "strategies": ["ma_cross", "macd_cross"]})
    assert r.status_code == 200, r.text
    rows = {x["strategy"]: x for x in r.json()["strategies"]}
    assert rows["macd_cross"]["error"] == "boom"
    assert rows["macd_cross"]["stats"] is None
    assert rows["ma_cross"]["stats"] is not None
    # 报错行必须排最后，不能因为 total_return 是 None 就排到第一
    assert r.json()["strategies"][-1]["strategy"] == "macd_cross"
