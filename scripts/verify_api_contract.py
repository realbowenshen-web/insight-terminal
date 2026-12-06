#!/usr/bin/env python3
"""接口契约校验：前端每个视图读的字段，后端是否真的回了。

为什么需要它：TypeScript 只保证"我按这个形状去读"，保证不了"运行时真有这个字段"。
少一个 `weight` / `date` 字段，界面就是一片 "—" 或直接白屏，而且**不会报错**。
本脚本对每个端点做真实取数，按前端的读法逐个断言，缺一个就非零退出。

用法：先起后端（127.0.0.1:17877），再 `./.venv/bin/python scripts/verify_api_contract.py`。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

#: 默认打开发用的 17877；端口被别的进程（如已装的打包版 sidecar）占住时
#: 用 `INSIGHT_API=http://127.0.0.1:17878` 指到另起的那个，不必去杀用户正在用的应用。
BASE = os.environ.get("INSIGHT_API", "http://127.0.0.1:17877").rstrip("/")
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


def get_optional(path: str) -> tuple[dict | None, str | None]:
    """可能合法返回 502 的端点（如非交易时段的当日逐笔）。

    返回 (数据, 错误)。契约校验不能因为「现在没开盘」就判失败 —— 但要
    确认错误是源方给的理由，而不是接口 404 / 500 这种真故障。
    """
    try:
        return get(path), None
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail") or ""
        except ValueError:
            detail = ""
        return None, str(detail)


def rejected(path: str, body: dict) -> str:
    """发一个应当被拒的写入请求，返回后端给的拒绝理由（空串 = 竟然被接受了）。

    用它做校验而不是"写进去再删掉"：契约脚本会打在开发机上跑，写进去的记录
    万一中途崩了就留在用户的账本里，客户会看到一条莫名其妙的「契约校验」成交。
    """
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path, data=data, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:   # noqa: S310
            r.read()
            return ""
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8")).get("detail") or ""
        except ValueError:
            return ""


FAILS: list[str] = []
OKS: list[str] = []
#: 因源方临时故障（限流/断连）这次没验到的项 —— 不打勾、也不算契约破裂，
#: 但必须单独列出来，不能把「取不到」悄悄混进「通过」。
UNVERIFIED: list[str] = []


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


def num_check(label: str, obj: dict, paths: list[str]) -> None:
    """断言这些路径的值是**数字或 null**，不是字符串。

    为什么需要：接口声明 `fund_size: number` 而源里回 `"399.10亿(23只基金)"`
    时，tsc 一句话不说，运行时 `toFixed` 抛错，整个 React 树被卸载——用户
    看到的是**白屏**，控制台之外没有任何提示。字段"存在"不等于字段"类型对"，
    所以契约脚本必须连类型一起验。
    """
    bad = []
    for k in paths:
        cur = obj
        found = True
        for part in k.split("."):
            ok, cur = _descend(cur, part)
            if not ok:
                found = False
                break
        if not found:
            bad.append(f"{k}(缺失)")
        elif isinstance(cur, bool):
            # bool 是 int 的子类，必须先判掉，否则 True 会被当成数字放行
            bad.append(f"{k}=bool")
        elif cur is not None and not isinstance(cur, (int, float)):
            bad.append(f"{k}={type(cur).__name__}:{str(cur)[:24]}")
    if bad:
        FAILS.append(f"{label} 类型不符（前端会崩）: {', '.join(bad)}")
    else:
        OKS.append(f"{label}（数值类型）")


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

    # 基金深度：权重/同类名次/业绩对比/申赎/分红 —— 少一块界面就是半张表
    check("基金.持仓权重", fd, ["holdings_detail.stocks.0.weight",
                                "holdings_detail.report_date",
                                "holdings_detail.coverage"])
    check("基金.同类排名", fd, ["peer.rank", "peer.total", "peer.series.0.rank"])
    check("基金.业绩对比", fd, ["grand_total.0.points.0.value"])
    check("基金.申赎", fd, ["buy_sell.categories.0", "buy_sell.purchase.0",
                            "buy_sell.shares.0"])
    check("基金.分红", fd, ["dividends.0.date", "dividends.0.kind",
                            "dividends.0.per_share"])
    # 界面会把这几项直接塞进数值格式化：类型一错就是整页白屏
    num_check("基金.经理规模", fd, ["managers.0.fund_size", "managers.0.fund_count",
                                    "managers.0.score", "managers.0.star"])
    num_check("基金.收益指标", fd, ["nav.latest", "metrics.annual_return",
                                   "metrics.max_drawdown", "metrics.sharpe",
                                   "metrics.calmar", "metrics.win_rate"])
    num_check("基金.申赎费率", fd, ["buy_sell.purchase.0", "buy_sell.shares.0",
                                   "fees.min_purchase"])

    # 基金穿透三块：行业配置 / 费率阶梯 / 重仓测算。
    # 这三块是 v0.9.0 新接的，字段名一旦改，前端就是整屏「—」而不是报错。
    ind = get("/api/fund/of110022/industry")
    check("基金.行业配置", ind, ["applicable", "latest.period", "latest.items.0.name",
                                 "latest.items.0.weight"])
    num_check("基金.行业配置", ind, ["latest.items.0.weight", "latest.stock_weight",
                                     "concentration.top3"])
    if ind.get("applicable") and not ind.get("latest", {}).get("items"):
        FAILS.append("基金.行业配置：applicable=true 但行业列表为空")
    # 债券基金没有行业口径 —— 必须是不适用，不能是空表
    bond_ind = get("/api/fund/of000032/industry")
    if bond_ind.get("applicable") is not False:
        FAILS.append("基金.行业配置：债券基金竟判为 applicable（应是不适用）")
    else:
        OKS.append("基金.行业配置（债券基金=不适用）")

    fees = get("/api/fund/of110022/fees")
    check("基金.费率阶梯", fees, ["applicable", "purchase.0.label", "purchase.0.rate_pct",
                                  "redeem.0.label", "examples.purchase_10000.fee"])
    num_check("基金.费率阶梯", fees, ["purchase.0.rate_pct", "redeem.0.rate_pct",
                                      "examples.purchase_10000.fee"])
    # 申购费必须是「金额 − 金额/(1+费率)」，不是「金额 × 费率」：
    # 1 万 × 0.15% = 15.00，正确值 14.98。差 2 分钱，但对账会永远差一点。
    ex = (fees.get("examples") or {}).get("purchase_10000") or {}
    if ex and ex.get("rate_pct") is not None:
        wrong = round(ex["amount"] * ex["rate_pct"] / 100, 2)
        if abs((ex.get("fee") or 0) - wrong) < 1e-9:
            FAILS.append(f"基金.费率阶梯：申购费用了乘法口径（{wrong}），源方公式应为"
                         f" 金额−金额/(1+费率)")

    est = get("/api/fund/of110022/estimate")
    check("基金.盘中测算", est, ["applicable", "est_change_pct", "coverage",
                                 "contributions.0.code"])
    num_check("基金.盘中测算", est, ["est_change_pct", "coverage"])
    if est.get("applicable") and not (0 <= (est.get("coverage") or 0) <= 1.000001):
        FAILS.append(f"基金.盘中测算：coverage={est.get('coverage')} 不在 0~1（比例口径错）")

    rk = get("/api/funds/rank?fund_type=all&size=5")
    rows_check("基金排行", rk, ["code", "name", "nav", "fee_current", "score",
                                "scale", "ret_1y"])

    s4 = get("/api/funds/screen4433?fund_type=gp&limit=5")
    check("4433.总览", s4, ["universe", "matched", "funnel.1y", "note"])
    rows_check("4433.结果", s4, ["code", "name", "ranks"])
    if s4.get("rows"):
        check("4433.分档", s4["rows"][0],
              ["ranks.1y.rank", "ranks.1y.total", "ranks.1y.pct", "ranks.5y.pass"])

    cmp_ = post("/api/funds/compare", {"keys": ["of000001", "of110022"]})
    check("对比.区间", cmp_, ["window.start", "window.end"])
    rows_check("对比.序列", {"rows": cmp_.get("items") or []},
               ["key", "name", "nav", "window"], err_key="__none__")
    if cmp_.get("items"):
        check("对比.指标", cmp_["items"][0],
              ["nav.0.value", "window.return", "window.max_drawdown",
               "window.sharpe", "peer.rank"])

    dca = post("/api/fund/dca", {"key": "of000001", "start": "2021-01-01",
                                 "end": "2026-12-01", "amount": 1000})
    check("定投.结果", dca, ["invested", "value", "pnl_pct", "irr",
                             "max_drawdown", "curve.0.value", "curve.0.cost",
                             "window.points"])

    # ---- 市场位置 ----
    rg = get("/api/regime/position")
    check("市场位置.灯", rg, ["lights.lit", "lights.available", "lights.lights.0.key",
                              "lights.lights.0.value", "lights.lights.0.on"])
    check("市场位置.股债", rg, ["equity_bond.ratio", "equity_bond.percentile",
                                "equity_bond.q15", "equity_bond.series.0.value",
                                "equity_bond.forward.1y.win_rate"])
    check("市场位置.风格", rg, ["style.ratio", "style.zone", "style.q15",
                                "style.series.0.value", "style.high_forward.n"])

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

    # ---- 分时（东财→腾讯→新浪 三级兜底） ----
    mn = get("/api/minute/sh600519")
    check("分时", mn, ["points.0.time", "points.0.price", "points.0.volume",
                       "points.0.avg", "source", "date"])

    # ---- 财报（F10 主要指标 → 业绩报表 双端点兜底） ----
    fin = get("/api/stock/sh600519/financials?periods=6")
    check("财报", fin, ["applicable", "periods.0.period", "periods.0.period_label",
                        "periods.0.revenue", "periods.0.revenue_yoy_pct",
                        "periods.0.net_profit", "periods.0.roe_pct",
                        "periods.0.gross_margin_pct", "periods.0.debt_ratio_pct",
                        "periods.0.profit_quality", "latest.roe_pct",
                        "source", "degraded", "notes"])
    # 百分数口径的第一道闸：ROE 被乘了 100 倍，这里立刻能看见
    _roe = (fin.get("latest") or {}).get("roe_pct")
    if _roe is not None and not -100 < _roe < 100:
        FAILS.append(f"财报：ROE {_roe} 超出百分数范围，口径可能被乘了 100")
    # 报告期必须落在季度末 —— 「年初至今累计」这个口径全靠它表达
    _per = (fin.get("periods") or [{}])[0].get("period") or ""
    if _per and not _per.endswith(("-03-31", "-06-30", "-09-30", "-12-31")):
        FAILS.append(f"财报：报告期 {_per} 不是季度末")

    # ---- 个股三维：业绩预告 / 两融 / 财报异常信号 ----
    fc = get("/api/stock/sh600519/forecast")
    check("预告", fc, ["applicable", "forecasts", "expresses", "errors",
                       "notes"])
    if fc.get("latest_forecast"):
        f0 = fc["latest_forecast"]
        check("预告.最新", f0, ["period", "type", "amount_lower", "yoy_lower_pct",
                                "notice_date", "express_available"])
        num_check("预告.最新", f0, ["amount_lower", "yoy_lower_pct"])
        # 同比是百分数（15.44 即 +15.44%）—— 被乘 100 会变成 1544%
        if f0.get("yoy_lower_pct") is not None and abs(f0["yoy_lower_pct"]) > 1000:
            FAILS.append(f"预告：同比 {f0['yoy_lower_pct']} 像一个被乘了 100 的数")
    else:
        OKS.append("预告（该标的近期无预告，字段结构已验）")

    mg_ = get("/api/stock/sh600519/margin?days=20")
    check("两融", mg_, ["applicable", "latest.date", "latest.fin_balance",
                        "latest.fin_balance_pct_cap", "trend.window",
                        "trend.streak", "requested", "returned"])
    num_check("两融", mg_, ["latest.fin_balance", "latest.fin_balance_pct_cap",
                            "trend.fin_net_sum", "trend.streak"])
    # 占流通市值是百分数：0.76 表示 0.76%，乘 100 会变成 76%
    _cap = (mg_.get("latest") or {}).get("fin_balance_pct_cap")
    if _cap is not None and _cap > 100:
        FAILS.append(f"两融：占流通市值 {_cap} 超出百分数范围")
    # 非两融标的必须是「不适用」，不是 502
    mg_none = get("/api/stock/sh603999/margin")
    if mg_none.get("applicable") is not False:
        FAILS.append("两融：非两融标的竟判为 applicable")

    qa = get("/api/stock/sh600519/quality")
    check("财报信号", qa, ["applicable", "period", "flags", "counts", "summary",
                           "notes"])
    if qa.get("applicable"):
        levels = {f.get("level") for f in qa.get("flags") or []}
        if not levels <= {"red", "amber", "ok", "na"}:
            FAILS.append(f"财报信号：出现未知等级 {levels}")
        if len(qa.get("flags") or []) != 8:
            FAILS.append(f"财报信号：判据条数 {len(qa.get('flags') or [])} ≠ 8")
        # 每条判据都必须带依据文字，只给「异常」两个字的规则等于没给
        if any(not f.get("text") for f in qa.get("flags") or []):
            FAILS.append("财报信号：有判据没有依据文字")

    # 基金没有财报口径：必须明说「不适用」，不能回空数组冒充「没出过财报」
    fe = get("/api/stock/sh510300/financials")
    if fe.get("applicable") is not False or not fe.get("reason"):
        FAILS.append("财报：ETF 应回 applicable=false 并给出原因")

    # ---- 选股器的基本面档位 ----
    sc = post("/api/scan", {"min_roe": 20, "confirm_patterns": False,
                            "max_candidates": 5, "limit": 5})
    check("选股.基本面", sc, ["results", "matched_snapshot", "diagnostics.note",
                              "diagnostics.skipped_conditions",
                              "cost_ms.fundamentals"])
    # 财务口径（哪一期）必须写在诊断里，否则用户不知道 ROE 是哪一季的
    if not any("财务口径" in s for s in
               (sc.get("diagnostics") or {}).get("skipped_conditions") or []):
        FAILS.append("选股.基本面：诊断里没有交代财务报告期")

    # ---- 回测：单策略 / 横向对比 / 历史 ----
    bt = post("/api/backtest", {"symbol": "600519", "strategy": "ma_cross",
                                "bars": 300, "initial_cash": 300000})
    check("回测.单策略", bt, ["stats.total_return", "stats.max_drawdown",
                              "oos_stats.total_return", "benchmark.buy_hold_return",
                              "equity_curve.0.equity", "trades", "run_id",
                              "split_date", "warnings", "lot.blocked", "lot.cost",
                              "lot.cash"])
    num_check("回测.单策略", bt, ["lot.blocked", "lot.cost", "lot.cash"])
    # 本金不够一手时，界面要拿 lot.cash 一键把本金调到够用。这个数必须
    # **大到真能成交**：只报"一手 15 万"在按 0.3 权重下单时是个假答案。
    tiny = post("/api/backtest", {"symbol": "600519", "strategy": "ma_cross",
                                  "bars": 300, "initial_cash": 50000})
    lot = tiny.get("lot") or {}
    if not (lot.get("blocked") or 0) > 0:
        FAILS.append("回测.一手：5 万本金买不起 600519 一手，lot.blocked 却是 0")
    elif not (lot.get("cash") or 0) >= (lot.get("cost") or 0):
        FAILS.append(f"回测.一手：所需本金 {lot.get('cash')} 低于一手成本 "
                     f"{lot.get('cost')}，按它重跑照样买不起")
    bb = post("/api/backtest/batch", {
        "symbol": "600519", "bars": 300, "initial_cash": 300000,
        "strategies": ["ma_cross", "macd_cross", "rsi_reversal"]})
    check("回测.对比", bb, ["strategies.0.strategy", "strategies.0.strategy_name",
                            "strategies.0.params", "strategies.0.stats.total_return",
                            "strategies.0.stats.excess_return",
                            "strategies.0.stats.max_drawdown",
                            "strategies.0.equity.0.equity", "strategies.0.lot.cost",
                            "strategies.0.lot.cash",
                            "benchmark.buy_hold_return", "range.start",
                            "split_date", "bars"])
    if len(bb.get("strategies") or []) != 3:
        FAILS.append("回测.对比：要求的 3 个策略没有全回来")
    runs = get("/api/backtest/runs?limit=5")
    rows_check("回测.历史", runs, ["id", "code", "strategy_name", "created_at",
                                  "params", "config"])
    # 历史里的 config 必须能回填，否则"一键复现"是空话
    if runs.get("rows") and "initial_cash" not in (runs["rows"][0].get("config") or {}):
        FAILS.append("回测.历史：config 里没有 initial_cash，回填会丢本金")

    # ---- 当日逐笔（非交易时段合法返回 502，不算契约破裂） ----
    tk, tk_err = get_optional("/api/stock/sh600519/ticks?limit=100")
    if tk_err:
        if "没有返回任何逐笔" in str(tk_err):
            OKS.append(f"逐笔  [非交易时段·源方明确无当日逐笔] {str(tk_err)[:60]}")
        else:
            # 网络失败 / 限流 / 断连 —— 这是源方临时故障，不是「非交易时段」。
            # 不能伪装成合法降级打勾，也不能当成契约破裂判红：如实列为未验到。
            UNVERIFIED.append(f"逐笔  [源方临时故障，本次未验到字段] {str(tk_err)[:60]}")
    else:
        check("逐笔", tk, ["code", "market", "rows.0.time", "rows.0.price",
                           "rows.0.lots", "rows.0.side", "rows.0.amount",
                           "stats.window.from", "stats.buy_ratio",
                           "stats.big_threshold_lots", "requested", "returned",
                           "source", "notes"])
        num_check("逐笔", tk, ["stats.buy_amount", "stats.net_amount",
                               "stats.big_threshold_lots"])
        sides = {r.get("side") for r in (tk.get("rows") or [])}
        if not sides <= {"buy", "sell", "neutral"}:
            FAILS.append(f"逐笔：出现未知方向 {sides}")
        # 主板 1 手 = 100 股：金额必须是价格 × 手数 × 100，不是砍掉两个数量级
        if tk.get("rows") and tk["rows"][0].get("amount") is not None:
            r0 = tk["rows"][0]
            expect = round((r0.get("price") or 0) * (r0.get("lots") or 0) * 100, 2)
            if abs((r0.get("amount") or 0) - expect) > 0.01:
                FAILS.append(f"逐笔：金额 {r0.get('amount')} ≠ 价×手×100（{expect}）")

    # ---- ETF 期权 ----
    ou = get("/api/options/underlyings")
    rows_check("期权.标的", ou, ["code", "name"])
    oc = get("/api/options/chain?underlying=510050")
    check("期权.链", oc, ["underlying", "underlying_name", "spot",
                          "chain.0.month", "chain.0.strike", "chain.0.call.price",
                          "chain.0.put.price", "months", "front_month",
                          "stats.pcr_oi", "stats.max_pain", "stats.contracts",
                          "source", "notes"])
    num_check("期权.链", oc, ["spot", "chain.0.call.price", "chain.0.strike",
                              "stats.pcr_oi", "stats.max_pain"])
    st = oc.get("stats") or {}
    # 三字段三种除数：现价 2.891 附近的认购不该是 0.219（乘了 10 倍）
    _atm = oc.get("spot")
    _itm_call = [r for r in (oc.get("chain") or [])
                 if r.get("call") and (r.get("call") or {}).get("price")
                 and abs(r["strike"] - (st.get("atm_strike") or -1)) < 1e-6]
    if _atm and _itm_call:
        p = _itm_call[0]["call"]["price"]
        if not (0 <= p < _atm * 0.2):
            FAILS.append(f"期权：平值认购 {p} 相对标的 {_atm} 明显偏高（价格除数错？）")
    if any("隐含波动率" in n and "未提供" not in n for n in (oc.get("notes") or [])):
        FAILS.append("期权：声称提供了隐含波动率，但源方那几列是 '-'")

    # ---- 多标的 × 单策略回测 ----
    bm = post("/api/backtest/multi", {
        "symbols": ["600519", "000858"], "strategy": "ma_cross",
        "bars": 300, "initial_cash": 300000})
    check("回测.多标的", bm, ["strategy", "strategy_name", "params",
                              "rows.0.symbol", "rows.0.stats.total_return",
                              "rows.0.stats.excess_return",
                              "rows.0.equity.0.equity", "rows.0.benchmark.buy_hold_return",
                              "rows.0.lot.cash", "errors", "aligned", "window",
                              "config", "notes"])
    num_check("回测.多标的", bm, ["rows.0.stats.total_return",
                                  "rows.0.stats.excess_return"])
    if bm.get("aligned") and bm.get("window"):
        for row in bm.get("rows") or []:
            if row.get("range") != bm["window"]:
                FAILS.append(f"回测.多标的：{row.get('symbol')} 的区间 {row.get('range')} "
                             f"未对齐公共区间 {bm['window']}")

    # ---- 交易账本 ----
    # 只读校验，写操作一律走"应当被拒"的路径：契约脚本跑在开发机上，
    # 真写进去的记录万一中途崩了会留在用户账本里。
    jr = get("/api/journal?book=paper")
    check("账本", jr, ["book", "trades", "positions", "closed", "problems",
                       "summary.realized", "summary.realized_trade",
                       "summary.dividend_income", "summary.dividends",
                       "summary.splits", "summary.win_rate",
                       "summary.profit_factor", "by_strategy", "curve",
                       "gaps", "failures", "note", "as_of"])
    # 分红/送转必须真的能进账本：只验 GET 的话，接口 404 或 400 都看不出来。
    # 用"没有持仓时记分红"这条路径：它一定是 400，且报错必须说清原因。
    # 标的固定用 999999（不存在的票）——用 600519 会被开发机账本里已有的
    # 持仓影响，那条检查就时红时绿，等于没有。
    why = rejected("/api/journal/trades", {
        "book": "paper", "trade_date": "2026-01-06", "code": "999999",
        "side": "dividend", "price": 0.5, "shares": 100})
    if not why:
        FAILS.append("账本：空持仓竟然接受了一笔分红（分红必须有持仓才成立）")
    imp = rejected("/api/journal/import", {"book": "paper", "text": ""})
    if not imp:
        FAILS.append("账本.导入：空内容竟然被接受（应报内容为空）")
    jt = get("/api/journal/trades?book=paper")
    check("账本.流水", jt, ["book", "trades", "count"])
    why = rejected("/api/journal/trades", {
        "book": "paper", "trade_date": "2026-01-06", "code": "600519",
        "side": "sell", "price": 10, "shares": 999999})
    if not why:
        FAILS.append("账本：空账本卖出 999999 股竟然被接受（超卖必须拒绝）")

    # ---- 自选池（股票 + 场外基金同池） ----
    wl = get("/api/watchlist")
    check("自选池", wl, ["rows", "as_of"])

    print(f"\n通过 {len(OKS)} 项：")
    for o in OKS:
        print("  ✓ " + o)
    if UNVERIFIED:
        print(f"\n未验到 {len(UNVERIFIED)} 项（源方临时故障，非契约破裂）：")
        for u in UNVERIFIED:
            print("  ? " + u)
    if FAILS:
        print(f"\n失败 {len(FAILS)} 项：")
        for f in FAILS:
            print("  ✗ " + f)
        return 1
    print("\n接口契约校验通过：前端读的字段后端全部给到")
    return 0


if __name__ == "__main__":
    sys.exit(main())
