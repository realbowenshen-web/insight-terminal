"""组合评估：把一堆持仓算成"这套配置到底怎么样"。

投资者真正会问的六个问题，这里逐一回答：
  1. 我赚了多少？        → 市值 / 成本 / 浮动盈亏 / 收益率
  2. 我承担了多大风险？  → 组合年化波动 / 最大回撤 / 夏普 / 卡玛
  3. 是不是押注太集中？  → HHI、前 5 大占比、单一标的超限告警
  4. 我押在哪些行业？    → 行业暴露（股票按行业，基金按类别，未分类如实标）
  5. 谁在赚钱谁在亏？    → 逐只贡献归因（金额 + 权重百分点）
  6. 持仓之间是不是在重复下注？ → 相关性矩阵（>0.8 提示分散是假的）

**设计原则：混合持仓是一等公民。** 股票、场内 ETF、场外基金必须能在
同一个组合里共存并统一计算 —— 这正是"不能做成孤岛"的具体落点：
组合层不关心标的是哪类，只消费 `{最新价, 历史序列}` 两个统一输出。

铁律：
  - 取不到价格的标的**留下来并标 `priced=False`**，不静默丢弃 ——
    丢一只会让总市值凭空少一块，用户还以为是平台算错。
  - 缺价格的标的不参与权重与指标计算，但要在 `warnings` 里点名。
  - 组合历史序列按**共同交易日**对齐，缺失日用前值不参与收益计算（不补 0）。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import analytics as ana
from . import funds
from . import indicators as ind
from . import sources
from .sources import KIND_FUND_OTC, MARKET_OTC, SourceError

#: 单一标的权重告警线。超过就提示"这一只决定你的生死"，但不禁止 ——
#: 集中不必然错（真看好就该重仓），平台只负责把风险摆到台面上。
SINGLE_WARN = 0.30
#: 前 5 大合计告警线
TOP5_WARN = 0.70


def _series_for(code: str, market: str, kind: str, days: int = 150) -> dict:
    """取某标的的 {日期: 收盘/净值} + 元信息。股票/场内/场外同一出口。"""
    if kind == KIND_FUND_OTC or market == MARKET_OTC:
        d = funds.otc_detail(code)
        pts = d["nav"]["points"][-days:]
        return {"name": d.get("name"), "kind": kind,
                "level": {p["date"]: p.get("adj") or p.get("nav") for p in pts},
                "latest": d["nav"]["latest"], "latest_date": d["nav"]["latest_date"],
                "source": d["source"], "industry": None}
    rows, src = sources.fetch_kline_daily(code, market, limit=days)
    level = {r.date: r.close for r in rows if r.close is not None}
    latest = None
    latest_date = None
    if level:
        latest_date = max(level)
        latest = level[latest_date]
    industry = None
    name = None
    try:
        q = sources.fetch_quote(code, market)
        name = q.get("name")
        industry = q.get("industry")
        if q.get("price") is not None:
            latest = q["price"]      # 实时价优先于日K收盘
            latest_date = datetime.now().strftime("%Y-%m-%d")
    except SourceError:
        pass
    return {"name": name, "kind": kind, "level": level,
            "latest": latest, "latest_date": latest_date,
            "source": src, "industry": industry}


def _first_name(code: str, market: str, kind: str) -> str | None:
    try:
        if market == MARKET_OTC:
            return funds.otc_detail(code).get("name")
        return sources.fetch_quote(code, market).get("name")
    except (SourceError, RuntimeError):
        return None


def evaluate(holdings: list[dict], days: int = 150) -> dict:
    """评估组合。`holdings` 每项：{code, market, kind, shares, cost, name?}。"""
    if not holdings:
        # 空组合也要回**完整形状**。早先这里直接给 `{}`，前端按有仓的形状
        # 去读 `curve.map` / `concentration.alerts`，一进页面就抛 TypeError，
        # 整页被错误边界接住 —— 用户看到的是"这块界面渲染失败了"，
        # 而真实原因是"你还没有持仓"。空是正常状态，不是异常状态。
        return {
            "positions": [], "total_value": 0.0, "total_cost": 0.0,
            "pnl": None, "pnl_pct": None,
            "warnings": ["组合为空：先加一只持仓，这里才会有盈亏与风险指标"],
            "metrics": {
                "annual_return": None, "max_drawdown": None, "volatility": None,
                "sharpe": None, "sortino": None, "calmar": None,
                "win_rate": None, "samples": 0,
                "basis": "按当前权重回溯，非真实调仓路径",
            },
            "concentration": {
                "hhi": None, "grade": None, "top5": None, "count": 0,
                "max_weight": None, "alerts": [],
            },
            "industry": [],
            "correlation": {"keys": [], "names": [], "matrix": [], "high_pairs": []},
            "curve": [],
            "attribution": [],
            # 基准要显式给 None：少一个键，前端就可能把 undefined 当成
            # "基准为空数组"去画一条 0 线，那比不显示更糟。
            "benchmark": None,
            "priced_count": 0, "unpriced_count": 0,
            "as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    cache: dict[tuple[str, str], dict] = {}
    positions: list[dict] = []
    warnings: list[str] = []

    for h in holdings:
        code = str(h["code"])
        market = str(h["market"])
        kind = str(h.get("kind") or sources.classify_kind(code, market))
        shares = float(h.get("shares") or 0)
        cost = float(h.get("cost") or 0)
        if shares <= 0:
            warnings.append(f"{code} 份额为 0，已跳过")
            continue
        key = (code, market)
        if key not in cache:
            try:
                cache[key] = _series_for(code, market, kind, days)
            except (SourceError, RuntimeError, ValueError) as e:
                cache[key] = {"error": str(e), "level": {}, "latest": None,
                              "name": None, "kind": kind, "industry": None,
                              "source": None, "latest_date": None}
        s = cache[key]
        latest = s.get("latest")
        priced = latest is not None
        mv = latest * shares if priced else None
        cb = cost * shares
        positions.append({
            "code": code, "market": market, "kind": kind, "key": f"{market}{code}",
            "name": h.get("name") or s.get("name") or f"{market}{code}",
            "shares": shares, "cost": cost,
            "price": latest, "price_date": s.get("latest_date"),
            "market_value": mv, "cost_basis": cb,
            "pnl": (mv - cb) if mv is not None else None,
            "pnl_pct": ((mv / cb - 1) if cb else None) if mv is not None else None,
            "priced": priced,
            "source": s.get("source"),
            "industry": s.get("industry"),
            "error": s.get("error"),
        })

    priced = [p for p in positions if p["priced"]]
    unpriced = [p for p in positions if not p["priced"]]

    # 名称 / 行业补齐：走 ulist 批量接口（一次一条请求），不逐只打 stock/get。
    # 为什么必须补：行业暴露是组合评估的核心输出之一，而东财 `stock/get`
    # 一旦被拒（2026-12-06 整段 RemoteDisconnected），行业就全变"未知"，
    # 那一整块分析等于白做。
    need = [(p["code"], p["market"]) for p in priced
            if p["market"] in ("sh", "sz", "bj") and (not p.get("industry") or not p.get("name"))]
    if need:
        meta = sources.fetch_meta_batch(need)
        for p in priced:
            m = meta.get(p["key"]) or {}
            if not p.get("industry") and m.get("industry"):
                p["industry"] = m["industry"]
            if (not p.get("name") or p["name"] == p["key"]) and m.get("name"):
                p["name"] = m["name"]

    for p in unpriced:
        warnings.append(
            f"{p['name']}（{p['market']}{p['code']}）取不到价格，"
            f"已从市值与权重中剔除：{p.get('error') or '源未返回'}")

    total_value = sum(p["market_value"] for p in priced) if priced else 0.0
    total_cost = sum(p["cost_basis"] for p in priced) if priced else 0.0

    # ---- 权重与集中度 ----
    for p in priced:
        p["weight"] = (p["market_value"] / total_value) if total_value else None
    # 无价标的也要有 weight 字段（值 None），否则前端遍历会 KeyError ——
    # 「字段缺失」和「值为空」在 JSON 里是两回事，前者会让界面直接崩。
    for p in unpriced:
        p["weight"] = None

    weights = [p["weight"] for p in priced if p["weight"] is not None]
    hhi = ana.hhi(weights)
    top5 = ana.top_n_weight(weights, 5)
    conc = {
        "hhi": hhi, "grade": ana.concentration_grade(hhi),
        "top5": top5, "count": len(priced),
        "max_weight": max(weights) if weights else None,
        "alerts": [],
    }
    for p in priced:
        if p["weight"] and p["weight"] > SINGLE_WARN:
            conc["alerts"].append(
                f"{p['name']} 占 {p['weight'] * 100:.1f}%，超过 {SINGLE_WARN * 100:.0f}% "
                f"单票警戒线 —— 组合涨跌基本由它决定")
    if top5 is not None and top5 > TOP5_WARN and len(priced) > 5:
        # 只有持仓超过 5 只时这条才有意义 —— 3 只的组合"前 5 大占 100%"
        # 是恒等式，报出来就是噪音，会让用户对告警脱敏。
        conc["alerts"].append(
            f"前 5 大合计占 {top5 * 100:.1f}%，超过 {TOP5_WARN * 100:.0f}% —— "
            f"看似分散，实际仍是被少数几只决定")

    # ---- 行业 / 类别暴露 ----
    buckets: dict[str, float] = {}
    for p in priced:
        label = p.get("industry") or {
            "stock": "股票（行业未知）", "etf": "场内基金", "lof": "场内基金",
            "fund_otc": "场外基金",
        }.get(p["kind"], "未分类")
        if label in ("-", "", None):
            label = "股票（行业未知）"
        buckets[label] = buckets.get(label, 0.0) + (p["market_value"] or 0)
    industry = sorted(
        [{"name": k, "value": v,
          "weight": (v / total_value) if total_value else None}
         for k, v in buckets.items()],
        key=lambda x: -(x["value"] or 0))

    # ---- 组合历史序列（按共同日期对齐） ----
    # 复用已取到的序列，**不重新拉网**：一只票再拉一次 150 根日K，
    # 既慢一倍又把本来就限流的东财打得更狠，还可能两次结果不一致。
    series_metrics, corr, curve = _portfolio_series(priced, cache)

    # ---- 归因 ----
    attr_rows = [{
        "code": p["code"], "name": p["name"], "weight": p["weight"],
        "pnl": p["pnl"], "pnl_pct": p["pnl_pct"],
        "contrib": p["pnl"],          # 金额贡献：直接就是这只赚/亏了多少钱
    } for p in priced]
    attr_rows.sort(key=lambda x: -(x["pnl"] or 0))

    total_pnl = (total_value - total_cost) if priced else None
    return {
        "positions": sorted(positions, key=lambda p: -(p.get("market_value") or 0)),
        "total_value": total_value if priced else None,
        "total_cost": total_cost if priced else None,
        "pnl": total_pnl,
        "pnl_pct": (total_value / total_cost - 1) if total_cost else None,
        "concentration": conc,
        "industry": industry,
        "correlation": corr,
        "curve": curve,
        "benchmark": _benchmark(curve),
        "metrics": series_metrics,
        "attribution": attr_rows,
        "warnings": warnings,
        "priced_count": len(priced), "unpriced_count": len(unpriced),
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _portfolio_series(priced: list[dict], cache: dict) -> tuple[dict, dict, list]:
    """组合自身的历史序列 + 风险指标 + 相关性矩阵。

    组合日收益 = Σ(权重_i × 该标的日收益_i)。权重用**当前权重**
    （即"如果我按现在的仓位一直持有"），这是事后归因的标准做法；
    真实调仓路径需要交易流水，本平台没有，也不假装有。

    `cache` 就是 evaluate 里已取到的 {(code, market): series}，直接复用 ——
    重复取数会让限流中的源更早挂掉，也不利于"同屏数字同源"。
    """
    if not priced:
        return {}, {}, []
    keys = [f"{p['market']}{p['code']}" for p in priced]
    levels: dict[str, dict[str, float]] = {}
    for p, k in zip(priced, keys):
        s = cache.get((p["code"], p["market"])) or {}
        levels[k] = {d: v for d, v in (s.get("level") or {}).items() if v is not None}
    # 共同日期
    common = None
    for v in levels.values():
        ds = set(v)
        common = ds if common is None else (common & ds)
    dates = sorted(common or [])
    if len(dates) < 30:
        return ({"error": "共同交易日不足 30 天，无法算组合风险指标"}, {}, [])

    weights = {k: (p["weight"] or 0) for p, k in zip(priced, keys)}
    # 组合净值（起点 1.0）
    curve_vals = [1.0]
    per_ret: dict[str, list] = {k: [None] for k in keys}
    for i in range(1, len(dates)):
        d0, d1 = dates[i - 1], dates[i]
        r_port = 0.0
        for k in keys:
            prev, cur = levels[k].get(d0), levels[k].get(d1)
            r = None if (prev in (None, 0) or cur is None) else cur / prev - 1
            per_ret[k].append(r)
            if r is not None:
                r_port += weights[k] * r
        curve_vals.append(curve_vals[-1] * (1 + r_port))

    rets = ana.returns_from_levels(curve_vals)
    metrics = {
        "annual_return": ind.annualized_return(curve_vals, len(curve_vals)),
        "max_drawdown": ind.max_drawdown(curve_vals),
        "volatility": ind.volatility(rets),
        "sharpe": ind.sharpe(rets, 0.02),
        "sortino": ana.sortino(rets),
        "calmar": ana.calmar(curve_vals, len(curve_vals)),
        "win_rate": ana.win_rate(rets),
        "samples": len(curve_vals),
        "basis": "按当前权重回溯，非真实调仓路径",
    }
    curve = [{"date": d, "value": round(v, 6)} for d, v in zip(dates, curve_vals)]

    # 相关性矩阵（两两）
    matrix = []
    for i, a in enumerate(keys):
        row = []
        for b in keys:
            row.append(1.0 if a == b else ana.correlation(per_ret[a], per_ret[b]))
        matrix.append(row)
    corr = {"keys": keys,
            "names": [p["name"] for p in priced],
            "matrix": matrix,
            "high_pairs": _high_corr_pairs(keys, [p["name"] for p in priced], matrix)}
    return metrics, corr, curve


#: 默认基准：沪深300。为什么是它 —— A 股里机构与散户都拿它当"市场"，
#: 换成中证500 去比一个大盘股组合，超额收益会被"选错了指数"污染，
#: 用户看到的"跑赢"其实是风格差异。
BENCH_CODE, BENCH_MARKET, BENCH_NAME = "000300", "sh", "沪深300"


def _benchmark(curve: list[dict]) -> dict:
    """组合 vs 沪深300：同区间、同起点、同一条 y 轴。

    🔴 为什么非要这一块：组合页已经有年化、夏普、卡玛，但这些数字**没有参照系** ——
    年化 12% 在普涨年份是跑输，在暴跌年份是神迹。不给基准，用户只能自己脑补，
    而脑补的结论通常是"我赚钱了所以我会做"，这恰恰是最危险的那种自信。

    对齐口径：
      - 只在**组合曲线的日期轴**上取值（组合的共同交易日才是真实可比的）；
      - 基准某天没数据时**用前值结转**（同 `analytics.returns_from_levels`），
        不插值、不补 0；
      - 起点统一归一到 1.0，两条线可直接叠。

    诚实边界：沪深300 是**价格指数，不含分红**，而组合里的股票是含分红的
    （前复权）。所以算出来的超额收益对组合**有利**，约每年 2 个点。
    这一点必须写在 `note` 里，否则"跑赢基准"会被当成纯能力。
    """
    dates = [c["date"] for c in curve]
    vals = [c["value"] for c in curve]
    base = {"code": f"{BENCH_MARKET}{BENCH_CODE}", "name": BENCH_NAME,
            "note": "基准为沪深300 价格指数（不含分红），组合为前复权含分红口径 —— "
                    "超额收益对组合略有利，勿当纯 alpha"}
    if len(dates) < 2:
        return {**base, "error": "组合历史不足，无法与基准对比"}
    try:
        rows, src = sources.fetch_kline_daily(BENCH_CODE, BENCH_MARKET,
                                             limit=len(dates) + 20)
    except SourceError as e:
        return {**base, "error": str(e)}
    level = {r.date: r.close for r in rows if r.close is not None}
    if not level:
        return {**base, "error": "基准日K返回空行集（源异常，不是没有基准）"}

    # 起点：取 dates[0] 当天或之前最近一根，保证首日一定有权重
    last = None
    for d in sorted(level):
        if d <= dates[0]:
            last = level[d]
        else:
            break
    filled: list[float] = []
    for d in dates:
        if d in level:
            last = level[d]
        if last is None:
            return {**base, "error": "基准序列与组合的交易日无法对齐"}
        filled.append(last)

    b0 = filled[0]
    if not b0:
        return {**base, "error": "基准起点价格为 0，无法归一"}
    bcurve = [{"date": d, "value": round(v / b0, 6)} for d, v in zip(dates, filled)]
    p_ret = vals[-1] / vals[0] - 1 if vals[0] else None
    b_ret = filled[-1] / b0 - 1
    return {
        **base, "source": src,
        "curve": bcurve,
        "return": round(b_ret, 6),
        "max_drawdown": ind.max_drawdown([v / b0 for v in filled]),
        "portfolio_return": None if p_ret is None else round(p_ret, 6),
        # 超额 = 组合区间收益 - 基准区间收益（两个都是小数）
        "excess": None if p_ret is None else round(p_ret - b_ret, 6),
    }


def _high_corr_pairs(keys: list[str], names: list[str], m: list[list]) -> list[dict]:
    """相关性 > 0.8 的组合。

    为什么专门列出来：用户以为买 5 只就分散了，但如果它们相关性 0.9，
    实际是**同一个赌注下了 5 次**。这是组合评估里最容易被忽略的坑。
    """
    out = []
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            v = m[i][j]
            if v is not None and v > 0.8:
                out.append({"a": names[i], "b": names[j], "corr": round(v, 3)})
    out.sort(key=lambda x: -x["corr"])
    return out


# ---------------------------------------------------------------- 对外出口
# 交易账本（journal）必须和组合走**同一条取价路径**：否则同一只票在
# 「组合市值」和「账本市值」两处可能给出两个不同的价，用户第一反应是
# 平台算错了。这三个包装函数是为了让测试仍然能 patch `_series_for` /
# `_benchmark` 这类内部实现（包装函数在调用时才解析模块名）。
def series_for(code: str, market: str, kind: str, days: int = 150) -> dict:
    return _series_for(code, market, kind, days)


def first_name(code: str, market: str, kind: str) -> str | None:
    return _first_name(code, market, kind)


def benchmark(curve: list[dict]) -> dict:
    return _benchmark(curve)
