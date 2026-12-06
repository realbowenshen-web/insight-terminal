"""日K 取数与缓存命名空间的守卫。

这里守的是两个"看起来能用、实际在用错数据"的洞：

1. **新浪兜底真的能用**：东财 `push2his` 与腾讯 `ifzq` 在同一时刻双双不可用
   （2026-12-06 实测：前者 RemoteDisconnected，后者 WAF 拦截页 HTTP 501）。
   只有两家时指数择时整块空白。补新浪时又踩了第二个坑 —— 新浪顶层是**数组**，
   而 `_get_json` 强制 isinstance(dict)，数组被判"报文结构不符"，
   兜底代码写好了却永远走不到（`[sina] 报文结构不符: [{'day': ...`）。

2. **缓存键必须带 market**：`symbol` 只有 6 位代码，沪市指数 000001（上证）
   与深市股票 000001（平安银行）是同一个键。谁后写谁覆盖 ⇒ 用户打开平安银行
   可能拿到上证指数 3618 的价格去做买卖判断。这类错误不会崩、不会报错，
   只会让人拿错价决策，比崩溃严重。
"""
from __future__ import annotations

import os
import tempfile

import pytest

# 必须在 import app 前指到临时数据目录（与其他用例一致，避免污染真库）
os.environ.setdefault("INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-test-"))

from app import sources  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from app.sources import KlineRow, SourceError  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_data_dir(monkeypatch):
    """每个用例一个独立数据目录。

    为什么要隔离：`test_smoke` 在**模块导入时**改写全局 `INSIGHT_DATA_DIR`，
    而模块导入发生在用例收集阶段 —— 谁后导入谁决定目录，于是本文件里的
    `migrate()` 会把迁移标记写进 smoke 的库，让 smoke 的
    「migrate 返回 [1,2,3]」变成返回 `[]` 而误红（实测：2 failed）。
    那是测试互相污染，不是产品缺陷，必须在用例级隔开。
    """
    monkeypatch.setenv(
        "INSIGHT_DATA_DIR", tempfile.mkdtemp(prefix="insight-kline-"))


# ---------------------------------------------------------------- 新浪日K解析

def _sina_rows(n: int = 3, base: float = 3600.0) -> list[dict]:
    """新浪 getKLineData 的真实报文形状：顶层数组，字段全是字符串。"""
    out = []
    for i in range(n):
        out.append({
            "day": f"2026-12-0{i + 1}",
            "open": f"{base + i:.3f}",
            "high": f"{base + i + 10:.3f}",
            "low": f"{base + i - 10:.3f}",
            "close": f"{base + i + 5:.3f}",
            "volume": f"{1000 + i}0000",
        })
    return out


def test_sina_kline_accepts_array_payload(monkeypatch):
    """顶层是数组也必须解析成功。

    守卫要点：把 `_get_json` 换回"只认 dict"的旧实现，本用例必须报红。
    """
    payload = _sina_rows(3)
    monkeypatch.setattr(sources, "_http_get",
                        lambda *a, **k: _FakeResp(payload))
    rows = sources.fetch_sina_kline("000001", "sh", limit=3)
    assert len(rows) == 3
    assert rows[0].date == "2026-12-01"
    assert rows[-1].close == pytest.approx(3607.0)
    # 该源无成交额 —— 必须 None，不许补 0
    assert rows[0].amount is None
    assert rows[0].volume == pytest.approx(10000000.0)


def test_sina_kline_waf_page_is_source_error(monkeypatch):
    """拦截面（HTML）必须报"疑似拦截页"，不能读成空数据。"""
    monkeypatch.setattr(sources, "_http_get",
                        lambda *a, **k: _FakeResp(None, text="<html>waf</html>"))
    with pytest.raises(SourceError) as ei:
        sources.fetch_sina_kline("000001", "sh")
    assert "拦截页" in str(ei.value)


def test_sina_kline_empty_array_raises(monkeypatch):
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _FakeResp([]))
    with pytest.raises(SourceError) as ei:
        sources.fetch_sina_kline("000001", "sh")
    assert "空行集" in str(ei.value)


# ---------------------------------------------------------------- 回退链顺序

def _stub(monkeypatch, *, ok: set[str]):
    """让指定源成功、其余源抛错，用来钉住回退顺序。"""
    called: list[str] = []

    def mk(name, rows):
        def f(code, market, limit=500):
            called.append(name)
            if name not in ok:
                raise SourceError(name, "down")
            return rows
        return f

    rows = [KlineRow("2026-12-04", 1.0, 2.0, 3.0, 0.5, 10.0, None)]
    monkeypatch.setattr(sources, "fetch_eastmoney", mk("eastmoney", rows))
    monkeypatch.setattr(sources, "fetch_tencent", mk("tencent", rows))
    monkeypatch.setattr(sources, "fetch_sina_kline", mk("sina", rows))
    return called


def test_fallback_order_is_eastmoney_tencent_sina(monkeypatch):
    """三家全挂时，错误里必须按 东财→腾讯→新浪 顺序逐个留痕。"""
    called = _stub(monkeypatch, ok=set())
    with pytest.raises(SourceError) as ei:
        sources.fetch_kline_daily("000001", "sh")
    assert called == ["eastmoney", "tencent", "sina"]
    msg = str(ei.value)
    for name in ("eastmoney", "tencent", "sina"):
        assert f"[{name}]" in msg


def test_fallback_reaches_sina_when_first_two_down(monkeypatch):
    """东财+腾讯都挂时必须落到新浪，且源名如实回传 sina。"""
    _stub(monkeypatch, ok={"sina"})
    rows, src = sources.fetch_kline_daily("000001", "sh")
    assert src == "sina"
    assert len(rows) == 1


def test_fallback_prefers_eastmoney(monkeypatch):
    called = _stub(monkeypatch, ok={"eastmoney", "tencent", "sina"})
    _, src = sources.fetch_kline_daily("600519", "sh")
    assert src == "eastmoney"
    assert called == ["eastmoney"]      # 后面两家不该被调用


def test_fqt_follows_source(monkeypatch):
    """口径不能写死：新浪未复权，东财/腾讯前复权。"""
    assert sources.fqt_of("sina") == "none"
    assert sources.fqt_of("eastmoney") == "qfq"
    assert sources.fqt_of("tencent") == "qfq"


# ---------------------------------------------------------------- 缓存命名空间

def _reset_kline_table():
    conn = connect()
    try:
        migrate(conn)
        conn.execute("DELETE FROM kline_daily")
    finally:
        conn.close()


def test_kline_cache_isolates_index_from_stock(monkeypatch):
    """上证指数 sh000001 与深市 000001 必须各存一份，不互相覆盖。

    守卫要点：把 `_kline_series` 的读写改回只按 symbol（丢掉 market），
    第二段断言必然报红 —— 因为两只标的会共用同一个键。
    """
    from app.main import _kline_series

    _reset_kline_table()

    idx_rows = [KlineRow("2026-12-04", 3685.6, 3618.69, 3685.6, 3607.6, 5.3e10, None)]
    stk_rows = [KlineRow("2026-12-04", 12.10, 12.19, 12.25, 12.05, 1.1e8, 1.3e9)]

    def fake(code, market, limit=500):
        return (idx_rows, "sina") if market == "sh" else (stk_rows, "eastmoney")

    monkeypatch.setattr("app.main.fetch_kline_daily", fake)

    _kline_series("000001", "sh", refresh=True)
    _kline_series("000001", "sz", refresh=True)

    sh = _kline_series("000001", "sh")
    sz = _kline_series("000001", "sz")
    # 行数也要钉：只按 symbol 读时这里会变成 2 行（两套价格混在一条序列里）
    assert len(sh["rows"]) == 1
    assert len(sz["rows"]) == 1
    assert sh["rows"][-1][2] == pytest.approx(3618.69)   # 上证收盘
    assert sz["rows"][-1][2] == pytest.approx(12.19)     # 平安银行收盘


def test_kline_cache_marks_fqt_by_source(monkeypatch):
    """缓存里的 fqt 必须跟源一致；换源重取要清掉旧口径行，不许两套混存。"""
    from app.main import _kline_series

    _reset_kline_table()
    rows = [KlineRow("2026-12-04", 1.0, 2.0, 3.0, 0.5, 10.0, None)]

    monkeypatch.setattr("app.main.fetch_kline_daily",
                        lambda *a, **k: (rows, "eastmoney"))
    assert _kline_series("600519", "sh", refresh=True)["fqt"] == "qfq"

    monkeypatch.setattr("app.main.fetch_kline_daily",
                        lambda *a, **k: (rows, "sina"))
    assert _kline_series("600519", "sh", refresh=True)["fqt"] == "none"

    conn = connect()
    try:
        left = conn.execute(
            "SELECT DISTINCT fqt FROM kline_daily WHERE symbol='600519' AND market='sh'"
        ).fetchall()
    finally:
        conn.close()
    assert left == [("none",)]      # 旧 qfq 行已被清掉，不会混算


class _FakeResp:
    def __init__(self, data, text: str | None = None, status: int = 200):
        self._data = data
        self.text = text
        self.status_code = status

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


# ---------------------------------------------------------------- 批量报价兜底

def _sina_hq_text(names_prices: list[tuple[str, str, float, float]]) -> str:
    """新浪 `var hq_str_sh600519="..."` 报文（GBK，逗号分段）。

    字段顺序是接口死约定：0 名称 / 1 今开 / 2 昨收 / 3 现价 / 4 最高 / 5 最低 /
    8 成交量 / 9 成交额。
    """
    lines = []
    for sym, name, price, prev in names_prices:
        parts = [name, f"{prev:.2f}", f"{prev:.2f}", f"{price:.2f}",
                 f"{price + 1:.2f}", f"{price - 1:.2f}", "0", "0", "1234567", "9876543.0"]
        lines.append(f'var hq_str_{sym}="{",".join(parts)}";')
    return "\n".join(lines) + "\n"


class _HqResp:
    def __init__(self, text: str, status: int = 200):
        self.status_code = status
        self.content = text.encode("gbk")

    def json(self):
        raise ValueError("not json")


def test_quotes_sina_batch_parses_multiple_symbols(monkeypatch):
    """一次请求解析多只，且逗号不能被 URL 编码掉。

    守卫要点：把 `_http_get` 的调用改回 `params={"list": ...}`，requests 会把
    逗号转成 %2C，新浪把它当成一个不存在的代码返回空串 —— 状态码还是 200，
    自选页却整列横杠（实测踩过）。
    """
    text = _sina_hq_text([("sh600519", "贵州茅台", 1513.0, 1485.0),
                          ("sz000001", "平安银行", 12.19, 12.10)])
    seen: dict = {}

    def fake_get(url, params=None, **kw):
        seen["url"] = url
        seen["params"] = params
        return _HqResp(text)

    monkeypatch.setattr(sources, "_http_get", fake_get)
    out = sources.fetch_quotes_sina([("600519", "sh"), ("000001", "sz")])
    assert [r["code"] for r in out["rows"]] == ["600519", "000001"]
    assert out["missing"] == []
    assert out["rows"][0]["price"] == 1513.0
    assert out["rows"][0]["change_pct"] == pytest.approx(1.89, abs=0.01)
    # 逗号必须留在 URL 里
    assert "list=sh600519,sz000001" in seen["url"]
    assert seen["params"] is None


def test_quotes_sina_reports_missing_codes(monkeypatch):
    """源少给一只必须回传到 missing，不能静默吞掉。"""
    text = _sina_hq_text([("sh600519", "贵州茅台", 1513.0, 1485.0)])
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _HqResp(text))
    out = sources.fetch_quotes_sina([("600519", "sh"), ("000001", "sz")])
    assert out["missing"] == ["000001"]


def test_fetch_quotes_falls_back_to_sina_when_eastmoney_rejected(monkeypatch):
    """东财批量端点整段被拒 ⇒ 换新浪批量，并把"降级"说出来。

    2026-12-06 实测东财 ulist 与 push2his 同时 RemoteDisconnected；没有兜底时
    自选页只剩一列横杠，用户会以为平台坏了。
    """
    text = _sina_hq_text([("sh600519", "贵州茅台", 1513.0, 1485.0)])

    def bad_json(*a, **k):
        raise SourceError("eastmoney", "网络失败: RemoteDisconnected")

    monkeypatch.setattr(sources, "_get_json", bad_json)
    monkeypatch.setattr(sources, "_http_get", lambda *a, **k: _HqResp(text))
    out = sources.fetch_quotes(["600519"])
    assert out["source"] == "sina"
    assert out["rows"][0]["source"] == "sina"
    assert "新浪" in out["note"]
    # 该源不提供的字段必须是 None，不能补 0
    assert out["rows"][0]["volume_ratio"] is None
    assert out["rows"][0]["pe"] is None


def test_fetch_quotes_reports_both_failures(monkeypatch):
    """两家都挂：两条原因都要报，用户才知道不是"这只票没行情"。"""
    def bad_json(*a, **k):
        raise SourceError("eastmoney", "网络失败")

    def bad_get(*a, **k):
        return _HqResp("", status=503)

    monkeypatch.setattr(sources, "_get_json", bad_json)
    monkeypatch.setattr(sources, "_http_get", bad_get)
    with pytest.raises(SourceError) as ei:
        sources.fetch_quotes(["600519"])
    assert "eastmoney" in str(ei.value) and "sina" in str(ei.value)
