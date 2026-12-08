"""P15 App 融合升级单测：双温度 / 交易日历 / 8盏黄金坑 / 板块ETF映射 / 四大基金扫描 / 额度宝异动 / 自选四笔钱。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import fund_radar, regime, timing
from app.main import app

BJ = timezone(timedelta(hours=8))


def test_greed_temperature_honesty_partial_and_full():
    breadth = {
        "breadth": {
            "up": 3500, "down": 1500, "flat": 100, "valid": 5100,
            "up_ratio": 3500 / 5100, "up_5pct": 200, "down_5pct": 30,
            "limit_up": 80, "limit_down": 5,
        },
        "amount_in_yi": 15000.0,
    }
    # 缺估值与沪深300序列时：只计 4/6 分项，绝不伪装 6/6
    g4 = timing.greed_temperature(breadth, None, None)
    assert g4["counted_parts"] == 4
    assert g4["total_parts"] == 6
    assert g4["title"] == "贪婪温度（4/6 分项合成）"
    assert g4["score"] is not None and 50 < g4["score"] <= 100

    # 6 分项齐全时：满分项标题
    val_sum = {"grades": {"低估": 10, "偏低": 15, "中性": 20, "偏高": 10, "高估": 5}}
    closes = [3000 + i * 2.0 for i in range(250)]
    g6 = timing.greed_temperature(breadth, val_sum, closes)
    assert g6["counted_parts"] == 6
    assert g6["title"] == "贪婪温度（6 分项合成）"
    assert g6["score"] is not None

    # 全缺失时：score 必须为 None，不补 0
    g0 = timing.greed_temperature(None, None, None)
    assert g0["score"] is None
    assert g0["counted_parts"] == 0


def test_trading_calendar_sessions_and_holidays():
    # 周一 10:15 → 早盘交易中
    mon_am = timing.trading_calendar_status(datetime(2026, 12, 7, 10, 15, tzinfo=BJ))
    assert mon_am["is_trading_day"] is True
    assert mon_am["session"] == "早盘交易中"

    # 周一 12:00 → 午间休市
    mon_noon = timing.trading_calendar_status(datetime(2026, 12, 7, 12, 0, tzinfo=BJ))
    assert mon_noon["session"] == "午间休市"

    # 周一 15:30 → 已收盘
    mon_pm = timing.trading_calendar_status(datetime(2026, 12, 7, 15, 30, tzinfo=BJ))
    assert mon_pm["session"] == "已收盘"

    # 周日 → 休市
    sun = timing.trading_calendar_status(datetime(2026, 12, 6, 10, 0, tzinfo=BJ))
    assert sun["is_trading_day"] is False
    assert sun["session"] == "休市"

    # 国庆节 → 法定休市
    hol = timing.trading_calendar_status(datetime(2026, 10, 1, 10, 0, tzinfo=BJ))
    assert hol["is_trading_day"] is False
    assert "国庆" in hol["detail"]


def test_golden_pit_eight_lamps_and_tiers():
    keys = [x["key"] for x in regime.LIGHTS]
    assert len(keys) == 8
    assert "pcr" in keys and "net_new_high" in keys
    assert regime._golden_pit_tier(0)["level"] == "常态/非底部区"
    assert regime._golden_pit_tier(2)["level"] == "局部偏冷"
    assert regime._golden_pit_tier(4)["level"] == "底部信号聚集"
    assert regime._golden_pit_tier(6)["level"] == "极度底部区"


def test_sector_etf_mapping():
    semi = fund_radar.sector_etfs_for("半导体")
    assert any(x["code"] == "512480" for x in semi)
    ai = fund_radar.sector_etfs_for("人工智能概念")
    assert len(ai) >= 1
    assert fund_radar.sector_etfs_for("不存在的冷门词") == []


def test_fund_scanners_trend_volume_macd_and_short_guard():
    # 样本不足必须安全返回 None
    assert fund_radar._eval_inflection([1.0] * 10, [1.1] * 10, [0.9] * 10) is None
    assert fund_radar._eval_trend([1.0] * 10, [1.0] * 10) is None
    assert fund_radar._eval_volume([1.0] * 10, [1.0] * 10, [100.0] * 10) is None
    assert fund_radar._eval_macd([1.0] * 10, [0.9] * 10, [1.1] * 10) is None

    # 连续上涨趋势序列 → 命中趋势扫描
    closes = [1.0 + i * 0.01 for i in range(40)]
    opens = [c - 0.002 for c in closes]
    hit_t = fund_radar._eval_trend(closes, opens, min_run=2)
    assert hit_t is not None and hit_t["run_days"] >= 2

    # 尾部 3 日放量收阳 → 命中量势扫描
    vols = [100.0] * 37 + [200.0, 220.0, 250.0]
    hit_v = fund_radar._eval_volume(closes, opens, vols, min_run=3)
    assert hit_v is not None and hit_v["run_days"] >= 3


def test_quota_bao_status_region_and_change_detection():
    assert fund_radar._normalize_quota_status("暂停申购") == "suspended"
    assert fund_radar._normalize_quota_status("限大额") == "limited"
    assert fund_radar._normalize_quota_status("开放申购") == "open"
    assert fund_radar._normalize_quota_status("") == "unknown"

    assert fund_radar._classify_region("大成纳斯达克100联接(QDII)") == "美国"
    assert fund_radar._classify_region("易方达恒生科技ETF联接") == "亚太"
    assert fund_radar._classify_region("华安德国DAX30联接") == "欧洲"
    assert fund_radar._classify_region("南方原油QDII") == "商品"

    prev = {
        "000001": {"status": "suspended", "max_amount": None},
        "000002": {"status": "limited", "max_amount": 100.0},
        "000003": {"status": "limited", "max_amount": 1000.0},
        "000004": {"status": "limited", "max_amount": 500.0},
    }
    today = [
        {"code": "000001", "name": "基金A", "region": "美国", "status": "limited", "max_amount": 500.0},
        {"code": "000002", "name": "基金B", "region": "美国", "status": "limited", "max_amount": 1000.0},
        {"code": "000003", "name": "基金C", "region": "亚太", "status": "open", "max_amount": None},
        {"code": "000004", "name": "基金D", "region": "其他", "status": "limited", "max_amount": 100.0},  # 缩额不报利好
    ]
    changes = fund_radar.detect_quota_changes(today, prev)
    kinds = {c["code"]: c["kind"] for c in changes}
    assert kinds == {"000001": "reopened", "000002": "increased", "000003": "unlimited"}


def test_api_calendar_watchlist_patch_and_signals(monkeypatch, tmp_path):
    monkeypatch.setenv("INSIGHT_DATA_DIR", str(tmp_path))
    with TestClient(app) as client:
        # 1. 交易日历
        r_cal = client.get("/api/market/calendar")
        assert r_cal.status_code == 200
        assert "session" in r_cal.json()

        # 2. 自选四笔钱 PATCH（mock 行情防止测试打外网）
        monkeypatch.setattr("app.sources.fetch_quote", lambda c, m: {"name": "贵州茅台"})
        monkeypatch.setattr("app.sources.fetch_quotes", lambda keys: {"rows": [{"code": "600519", "name": "贵州茅台", "price": 1500.0, "change_pct": 1.2}], "missing": []})
        r_add = client.post("/api/watchlist", json={"code": "600519", "group_name": "核心宽基", "bucket": "长钱"})
        assert r_add.status_code == 200

        r_patch = client.patch("/api/watchlist/sh600519", json={"bucket": "进攻钱", "group_name": "行业进攻"})
        assert r_patch.status_code == 200

        r_list = client.get("/api/watchlist")
        assert r_list.status_code == 200
        row = r_list.json()["rows"][0]
        assert row["bucket"] == "进攻钱"
        assert row["group_name"] == "行业进攻"

        # 3. 信号流与已读
        r_sig = client.get("/api/workbench/signals")
        assert r_sig.status_code == 200
        assert r_sig.json()["rows"] == []
        assert client.post("/api/workbench/signals/read").status_code == 200

        # 4. 全平台备灾健康度 & 工具箱清单
        r_res = client.get("/api/resilience/health")
        assert r_res.status_code == 200
        assert "providers" in r_res.json()

        r_tb = client.get("/api/v300/toolbox")
        assert r_tb.status_code == 200
        assert len(r_tb.json()["tools"]) == 13


def test_resilience_failover_circuit_breaker_and_db_replay(monkeypatch, tmp_path):
    from app import resilience
    monkeypatch.setenv("INSIGHT_DATA_DIR", str(tmp_path))
    from app.db import connect, migrate
    c = connect()
    try:
        migrate(c)
    finally:
        c.close()

    resilience._HEALTH.clear()

    def bad_src():
        raise RuntimeError("RemoteDisconnected")

    def good_src():
        return {"rows": [{"code": "111027"}], "source": "sina_cb"}

    # 第一次失败自动切到 good_src 并落盘 DuckDB
    out = resilience.run_with_fallback(
        "test:cb",
        [("bad_v300", bad_src), ("sina_cb", good_src)],
        ttl_seconds=0,
    )
    assert out["rows"][0]["code"] == "111027"
    assert out["from_cache"] is False

    # 第二次 bad_src 连续失败触发熔断
    resilience.record_failure("bad_v300", "again")
    assert resilience.is_healthy("bad_v300") is False

    # 当全部实时源都挂掉时，自动回放 DuckDB 备灾快照，绝不抛错返回空白
    out2 = resilience.run_with_fallback(
        "test:cb",
        [("bad_v300", bad_src), ("sina_cb", bad_src)],
        ttl_seconds=0,
    )
    assert out2["from_cache"] is True
    assert out2["rows"][0]["code"] == "111027"
