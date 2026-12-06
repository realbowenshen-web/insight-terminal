#!/usr/bin/env python3
"""接口契约校验：前端每个视图读的字段，后端是否真的回了。

为什么需要它：TypeScript 只保证"我按这个形状去读"，保证不了"运行时真有这个字段"。
少一个 `weight` / `date` 字段，界面就是一片 "—" 或直接白屏，而且**不会报错**。
本脚本对每个端点做真实取数，按前端的读法逐个断言，缺一个就非零退出。

用法：先起后端（127.0.0.1:17877），再 `./.venv/bin/python scripts/verify_api_contract.py`。
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:17877"
TIMEOUT = 40


def get(path: str) -> dict:
    req = urllib.request.Request(BASE + path, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:      # noqa: S310
        return json.loads(r.read().decode("utf-8"))


def post(path: str, body: dict) -> dict:
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path, data=data, method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:      # noqa: S310
        return json.loads(r.read().decode("utf-8"))


FAILS: list[str] = []
OKS: list[str] = []


def _descend(cur, part: str):
    """按一段路径取值，**同时支持 dict 键与 list 下标**。

    🔴 早先这里只判 `isinstance(cur, dict)`，于是 `indices.0.price` 这种
    "列表第 0 项的字段"一律被判成缺失 —— 校验脚本自己报出 10 项假红，
    而接口字段其实全都在（`/api/market/overview` 的 `indices[0]` 确实有 `price`）。
    假红比不校验更糟：它会让人去改本来没问题的代码，也会让真红淹在里面。
    """
    if isinstance(cur, dict):
        return (True, cur[part]) if part in cur else (False, None)
    if isinstance(cur, list) and part.lstrip("-").isdigit():
        i = int(part)
        if -len(cur) <= i < len(cur):
            return True, cur[i]
    return False, None


def check(label: str, obj: dict, keys: list[str], err_key: str | None = None) -> None:
    """`keys` 用点号表示嵌套，如 `nav.latest` / `indices.0.price`。"""
    if err_key and obj.get(err_key):
        # 分块自带 error 是合法降级（源故障），但那块不能算通过
        OKS.append(f"{label}  [降级] {str(obj[err_key])[:60]}")
        return
    miss = []
    for k in keys:
        cur = obj
        for part in k.split("."):
            ok, cur = _descend(cur, part)
            if not ok:
                miss.append(k)
                break
        # 走到值为止：存在但为 null 算"字段在、值缺"（允许），
        # 路径本身不存在才算契约破裂。
    if miss:
        FAILS.append(f"{label} 缺字段: {', '.join(miss)}")
    else:
        OKS.append(label)


def rows_check(label: str, obj: dict, row_keys: list[str],
               rows_key: str = "rows", err_key: str = "error") -> None:
    rows = obj.get(rows_key)
    if not rows:
        FAILS.append(f"{label} 行集为空（{obj.get(err_key) or '无说明'}）")
        return
    miss = [k for k in row_keys if k not in rows[0]]
    if miss:
        FAILS.append(f"{label} 行缺字段: {', '.join(miss)}")
    else:
        OKS.append(f"{label}（{len(rows)} 行）")


def main() -> int:
    # ---- 首页 ----
    ov = get("/api/market/overview")
    check("总览.快照", ov, ["snapshot.fetched", "snapshot.source", "as_of"])
    check("总览.指数", ov, ["indices.0.price"])
    check("总览.情绪", ov, ["breadth.temperature", "breadth.breadth.up_ratio"])
    check("总览.行业", ov, ["sectors_industry.rows.0.change_pct"])
    # 场内基金行必须自带 market/kind —— 前端靠它决定跳基金页还是个股页
    check("总览.场内基金", ov, ["funds.rows.0.market", "funds.rows.0.kind",
                                "funds.rows.0.price"])
    check("总览.涨幅榜", ov, ["gainers.0.market", "gainers.0.change_pct"])

    # ---- 搜索（三段取数） ----
    s1 = get("/api/search?q=" + urllib.parse.quote("000001"))
    check("搜索.000001", s1, ["exact", "snapshot.fetched"])
    kinds = {h["kind"] for h in s1["rows"]}
    if "fund_otc" not in kinds:
        # 纯 6 位搜不到场外基金是可接受的（默认按场内查），但要能带前缀搜到
        s2 = get("/api/search?q=of000001")
        if not any(h["kind"] == "fund_otc" for h in s2["rows"]):
            FAILS.append("搜索：of000001 没能命中场外基金")
    s3 = get("/api/search?q=" + urllib.parse.quote("创新药"))
    if not s3["funds"]:
        FAILS.append("搜索：按名称搜基金为空（名录没生效）")
    else:
        OKS.append(f"搜索.名称搜基金（{len(s3['funds'])} 只）")

    # ---- 基金 ----
    fd = get("/api/fund/of000001")
    check("基金详情", fd, ["name", "nav.latest", "nav.points.0.adj",
                           "metrics.annual_return", "metrics.max_drawdown",
                           "metrics.sharpe", "metrics.basis", "metrics.period"])
    if fd.get("metrics", {}).get("basis") != "adj":
        FAILS.append("基金详情：metrics.basis 不是 adj（复权口径丢了）")
    fe = get("/api/fund/sh510300")
    check("场内基金详情", fe, ["name"])

    rk = get("/api/funds/rank?fund_type=all&size=5")
    rows_check("基金排行", rk, ["code", "name", "nav", "fee_current", "score",
                                "scale", "ret_1y"])

    # ---- 资金面 ----
    fb = get("/api/flow/board?limit=5")
    rows_check("资金面.北向", fb.get("northbound", {}), ["key", "label", "net_in",
                                                         "pending", "date"])
    rows_check("资金面.龙虎榜", fb.get("billboard", {}), ["code", "name", "net_buy",
                                                          "explain"])
    rows_check("资金面.大宗", fb.get("block_trade", {}), ["code", "premium"])
    rows_check("资金面.调研", fb.get("org_survey", {}), ["code", "org", "date"])
    check("资金面.调研日期", fb.get("org_survey", {}), ["date"])
    fb2 = get("/api/flow/stock/sh600519?days=10")
    rows_check("资金面.个股", fb2, ["date", "main"])
    # 国家队唯一可验证的高频路径：十大股东里的席位 + 宽基 ETF 份额代理
    hd = get("/api/flow/holders/sh601398?size=10")
    rows_check("资金面.十大股东", hd, ["holder", "ratio", "rank", "national_team"])
    check("资金面.股东报告期", hd, ["end_date", "has_national_team"])
    if not hd.get("has_national_team"):
        FAILS.append("十大股东：工行本期没识别到国家队（关键词匹配失效？）")

    # ---- 估值 ----
    by = get("/api/valuation/yield?days=30")
    check("估值.国债", by, ["date", "cn.10y", "history"])
    iv = get("/api/valuation/indices?limit=100")
    check("估值.指数全景", iv, ["items.0.pe_percentile", "distribution", "total"])
    sp = get("/api/valuation/spread")
    check("估值.股债性价比", sp, ["bond_10y", "rows.0.erp"])
    sv = get("/api/valuation/stock/sh600519")
    check("估值.个股分位", sv, ["pe_percentile", "grade", "samples", "sufficient"])

    # ---- 组合（混合持仓） ----
    pe = post("/api/portfolio/evaluate", {"holdings": [
        {"code": "sh600519", "shares": 100, "cost": 1400},
        {"code": "510300", "shares": 20000, "cost": 4.0},
        {"code": "of000001", "shares": 10000, "cost": 1.0},
    ], "days": 120})
    check("组合.总览", pe, ["total_value", "pnl_pct", "priced_count"])
    rows_check("组合.持仓", {"rows": pe.get("positions") or []},
               ["key", "name", "kind", "weight", "market_value", "priced"],
               err_key="__none__")
    check("组合.集中度", pe, ["concentration.hhi", "concentration.grade",
                              "concentration.max_weight", "concentration.alerts"])
    check("组合.相关性", pe, ["correlation.keys", "correlation.matrix",
                              "correlation.high_pairs"])
    check("组合.曲线", pe, ["curve.0.value"])
    # 基准对比：没有它，"年化 12%" 就没有参照系（牛里跑输、熊里封神都长一样）
    check("组合.基准", pe, ["benchmark.code", "benchmark.curve.0.value",
                            "benchmark.portfolio_return", "benchmark.excess"])
    check("组合.归因", pe, ["attribution.0.contrib"])
    check("组合.行业", pe, ["industry.0.weight"])
    check("组合.估值", pe, ["valuation.coverage"])

    # ---- 自选池（股票 + 场外基金同池） ----
    wl = get("/api/watchlist")
    check("自选池", wl, ["rows", "as_of"])

    print(f"\n通过 {len(OKS)} 项：")
    for o in OKS:
        print("  ✓ " + o)
    if FAILS:
        print(f"\n失败 {len(FAILS)} 项：")
        for f in FAILS:
            print("  ✗ " + f)
        return 1
    print("\n接口契约校验通过：前端读的字段后端全部给到")
    return 0


if __name__ == "__main__":
    sys.exit(main())
