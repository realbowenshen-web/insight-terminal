"""选股扫描器。

两段式设计（性能关键）：
- 第一段「快照筛选」：用东财全市场快照（5566 只，一次请求）按价格/涨跌幅/量比/换手/
  市值/资金流筛出候选池 —— 秒级；
- 第二段「形态确认」：只对候选池（上限 40 只）拉日K算技术形态 —— 避免 5000 次请求打爆源。

铁律：字段缺失分两种 —— 全市场都没有（条件整体不生效并明示）与个别缺失
（按不满足处理）。两种都必须写进 `skipped_conditions` 让用户看见，
不许让"源不提供某字段"伪装成"今天没有符合条件的股票"。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import fundamentals
from . import indicators as ind
from . import sources


@dataclass
class Filter:
    """全市场快照筛选条件。None = 不限。"""
    min_price: float | None = None
    max_price: float | None = None
    min_change_pct: float | None = None      # 当日涨幅下限
    max_change_pct: float | None = None
    min_volume_ratio: float | None = None    # 量比下限（放量）
    min_turnover: float | None = None        # 换手率下限 %
    max_turnover: float | None = None
    min_market_cap: float | None = None      # 亿元
    max_market_cap: float | None = None
    min_amount: float | None = None          # 成交额下限（亿元）
    max_pe: float | None = None              # 市盈率上限（排除高估）
    min_pe: float | None = None
    max_pb: float | None = None
    min_main_inflow: float | None = None     # 主力净流入下限（万元）
    industry: str | None = None              # 行业包含
    exclude_st: bool = True                  # 排除 ST/退
    exclude_new: bool = True                 # 排除 N/C 开头（新股）
    # ---- 基本面。**百分数口径**，与 `fundamentals.PERIOD_KEYS` 同名 ----
    min_roe: float | None = None             # 加权 ROE 下限 %
    min_revenue_yoy: float | None = None     # 营收同比下限 %
    min_profit_yoy: float | None = None      # 归母净利同比下限 %
    min_gross_margin: float | None = None    # 毛利率下限 %

    @property
    def needs_fundamentals(self) -> bool:
        """是否要用全市场财报快照。用不到就别去翻 12 页 —— 那是 2 秒。

        为什么不复用 `apply()` 里的空值判断：那一步只能看到「字段有没有值」，
        看不到「这次筛选有没有要求」。没有基本面条件却去取财报，等于每次
        点扫描都白等 2 秒，还会在源限流时把本来能出结果的扫描拖成 502。
        """
        return any(v is not None for v in (
            self.min_roe, self.min_revenue_yoy,
            self.min_profit_yoy, self.min_gross_margin))

    def apply(self, rows: list[dict]) -> tuple[list[dict], list[str]]:
        """返回 (命中行集, 条件诊断)。

        **两类缺失必须分开对待**（这里踩过坑）：
        - 该字段在**全市场都取不到**（如新浪源不提供量比）⇒ 这个条件本次**整体不生效**，
          否则结果恒为 0 行，用户会读成"今天没有符合条件的股票" —— 那是把源缺陷说成市场结论；
        - 只是**个别标的缺失** ⇒ 按不满足处理（保守，宁可漏掉不可放过），并写明多少只受影响。
        """
        notes: list[str] = []
        checks = [
            ("price", "价格", self.min_price, self.max_price, 1),
            ("change_pct", "涨跌幅", self.min_change_pct, self.max_change_pct, 1),
            ("volume_ratio", "量比", self.min_volume_ratio, None, 1),
            ("turnover", "换手率", self.min_turnover, self.max_turnover, 1),
            ("market_cap", "总市值(亿)", self.min_market_cap, self.max_market_cap, 1e8),
            ("amount", "成交额(亿)", self.min_amount, None, 1e8),
            ("pe", "市盈率", self.min_pe, self.max_pe, 1),
            ("pb", "市净率", None, self.max_pb, 1),
            ("main_inflow", "主力净流入(万)", self.min_main_inflow, None, 1e4),
            # 基本面：值本身就是百分数，scale=1；缺失由上下两遍逻辑统一处理
            ("roe_pct", "ROE", self.min_roe, None, 1),
            ("revenue_yoy_pct", "营收同比", self.min_revenue_yoy, None, 1),
            ("net_profit_yoy_pct", "净利同比", self.min_profit_yoy, None, 1),
            ("gross_margin_pct", "毛利率", self.min_gross_margin, None, 1),
        ]

        # ---- 第一遍：判断每个条件在当前快照上能不能真的生效 ----
        active: list[tuple[str, str, float | None, float | None, float]] = []
        total = len(rows)
        for key, label, lo, hi, scale in checks:
            if lo is None and hi is None:
                continue
            have = sum(1 for r in rows if r.get(key) is not None)
            if have == 0:
                notes.append(f"{label} 条件本次未生效：快照源不提供该字段"
                             f"（{total} 只中 0 只有值）")
                continue
            if have < total:
                notes.append(f"{label} 在 {total - have} 只上缺失，缺失按不满足处理")
            active.append((key, label, lo, hi, scale))

        industry_ok = True
        if self.industry:
            have_ind = sum(1 for r in rows if r.get("industry"))
            if have_ind == 0:
                notes.append("行业条件本次未生效：快照源不提供行业归属"
                             f"（{total} 只中 0 只有值）")
                industry_ok = False

        # ---- 第二遍：逐只判定 ----
        out = []
        for r in rows:
            name = r.get("name") or ""
            if self.exclude_st and ("ST" in name.upper() or "退" in name):
                continue
            if self.exclude_new and name.startswith(("N", "C")):
                continue
            if self.industry and industry_ok and self.industry not in (r.get("industry") or ""):
                continue
            ok = True
            for key, _label, lo, hi, scale in active:
                v = r.get(key)
                if v is None:
                    ok = False          # 个别缺失：保守按不满足
                    break
                vv = v / scale if scale != 1 else v
                if lo is not None and vv < lo:
                    ok = False
                    break
                if hi is not None and vv > hi:
                    ok = False
                    break
            if ok:
                out.append(r)
        return out, notes


@dataclass
class PatternResult:
    code: str
    name: str
    price: float | None
    change_pct: float | None
    patterns: list[str] = field(default_factory=list)
    score: int = 0
    detail: dict = field(default_factory=dict)


def detect_patterns(bars: list) -> tuple[list[str], dict]:
    """从日K识别技术形态，返回 (命中形态列表, 明细数值)。"""
    if len(bars) < 65:
        return [], {"note": "数据不足 65 根"}
    close = [b.close for b in bars]
    high = [b.high for b in bars]
    low = [b.low for b in bars]
    vol = [b.volume for b in bars]
    i = len(bars) - 1
    if close[i] is None:
        return [], {"note": "最新收盘价缺失"}

    hits: list[str] = []
    detail: dict = {}

    m5, m10 = ind.sma(close, 5), ind.sma(close, 10)
    m20, m60 = ind.sma(close, 20), ind.sma(close, 60)
    if None not in (m5[i], m10[i], m20[i], m60[i]):
        if m5[i] > m10[i] > m20[i] > m60[i]:
            hits.append("均线多头排列")
        detail["ma"] = {"ma5": round(m5[i], 2), "ma10": round(m10[i], 2),
                        "ma20": round(m20[i], 2), "ma60": round(m60[i], 2)}
        if close[i] > m20[i]:
            hits.append("站上MA20")

    dif, dea, hist = ind.macd(close)
    if None not in (dif[i], dea[i], dif[i - 1], dea[i - 1]):
        detail["macd"] = {"dif": round(dif[i], 3), "dea": round(dea[i], 3)}
        if dif[i] > dea[i] and dif[i - 1] <= dea[i - 1]:
            hits.append("MACD金叉")
        elif dif[i] > dea[i]:
            hits.append("MACD多头")

    r14 = ind.rsi(close, 14)
    if r14[i] is not None:
        detail["rsi14"] = round(r14[i], 1)
        if r14[i] < 30:
            hits.append("RSI超卖")
        elif r14[i] > 70:
            hits.append("RSI超买")

    k, d, j = ind.kdj(high, low, close)
    if None not in (k[i], d[i]):
        detail["kdj"] = {"k": round(k[i], 1), "d": round(d[i], 1)}
        if k[i] > d[i] and k[i - 1] is not None and d[i - 1] is not None and k[i - 1] <= d[i - 1]:
            hits.append("KDJ金叉")

    up, mid, lo = ind.boll(close, 20)
    if None not in (up[i], lo[i]):
        detail["boll"] = {"upper": round(up[i], 2), "mid": round(mid[i], 2),
                          "lower": round(lo[i], 2)}
        if close[i] >= up[i]:
            hits.append("触布林上轨")
        elif close[i] <= lo[i]:
            hits.append("触布林下轨")

    vma = ind.sma(vol, 20)
    if vma[i] and vol[i] is not None and vma[i] > 0:
        ratio = vol[i] / vma[i]
        detail["volume_ratio_20"] = round(ratio, 2)
        if ratio > 1.8:
            hits.append("放量")

    # 20 日新高
    hi20 = [h for h in high[i - 19: i + 1] if h is not None]
    if hi20 and close[i] >= max(hi20) * 0.995:
        hits.append("20日新高")

    # 回撤（距 60 日高点）
    hi60 = [h for h in high[max(0, i - 59): i + 1] if h is not None]
    if hi60 and max(hi60) > 0:
        dd = close[i] / max(hi60) - 1
        detail["drawdown_from_60d_high"] = round(dd, 4)
        if dd < -0.25:
            hits.append("深度回撤")

    score = len([h for h in hits if not h.startswith(("RSI超买", "触布林上轨"))])
    return hits, {**detail, "score": score}


def scan(criteria: Filter, confirm_patterns: bool = True,
         max_candidates: int = 40, limit: int = 30) -> dict:
    """全市场选股。

    返回结构含 cost（各段耗时）与 diagnostics（被跳过条件、候选池规模），
    便于判断"筛出来少"是条件严还是数据缺。
    """
    import time
    t0 = time.time()
    all_rows = sources.fetch_all_a_shares()
    t1 = time.time()

    # 基本面：只在真要筛时取（12 页 ≈ 2s）。**取不到就报错**，不许退回
    # 「条件未生效」—— 用户勾了 ROE≥15 却收到全市场，那是把源故障说成
    # "今天合格的很多"，比空结果更有害。
    fin_note = None
    if criteria.needs_fundamentals:
        perf = fundamentals.fetch_performance_snapshot()
        hit = fundamentals.attach(all_rows, perf)
        miss = len(all_rows) - hit
        fin_note = f"财务口径 {perf['period']}（年初至今累计）：{hit} 只有该期数据"
        if miss:
            fin_note += f"，{miss} 只未披露该期财报，按不满足处理"
        if perf.get("truncated"):
            fin_note += (f"；源共 {perf['pages']} 页，只翻了前 "
                         f"{perf['pages_fetched']} 页，结果可能不完整")
    t1b = time.time()

    # 快照层排序：优先主力净流入，其次量比
    all_rows.sort(key=lambda r: (r.get("main_inflow") or 0), reverse=True)
    candidates, skipped = criteria.apply(all_rows)
    if fin_note:
        skipped.insert(0, fin_note)
    # 候选池按量比 + 涨幅综合排，取前 N 做形态确认
    candidates.sort(
        key=lambda r: (r.get("volume_ratio") or 0) * 2 + (r.get("change_pct") or 0),
        reverse=True,
    )
    pool = candidates[:max_candidates]
    t2 = time.time()

    results: list[PatternResult] = []
    errors = 0
    for r in pool:
        code = r.get("code") or ""
        if not code:
            continue
        try:
            _, market = sources.parse_symbol(code)
            krows, _src = sources.fetch_kline_daily(code, market, limit=160)
        except Exception:
            errors += 1
            continue
        bars = [
            type("B", (), {"date": k.date, "open": k.open, "close": k.close,
                           "high": k.high, "low": k.low, "volume": k.volume})()
            for k in krows if k.close is not None
        ]
        hits, detail = detect_patterns(bars)
        if not confirm_patterns or hits:
            results.append(PatternResult(
                code=code, name=r.get("name") or "",
                price=r.get("price"), change_pct=r.get("change_pct"),
                patterns=hits, score=int(detail.get("score", 0)),
                detail={**detail, "industry": r.get("industry"),
                        "turnover": r.get("turnover"),
                        "volume_ratio": r.get("volume_ratio"),
                        "main_inflow": r.get("main_inflow"),
                        "market_cap": r.get("market_cap"),
                        # 基本面原样带到结果里：用户按 ROE≥15 筛出来，
                        # 表里却看不到 ROE，就没法判断这条命中是真的还是碰巧
                        "roe_pct": r.get("roe_pct"),
                        "revenue_yoy_pct": r.get("revenue_yoy_pct"),
                        "net_profit_yoy_pct": r.get("net_profit_yoy_pct"),
                        "gross_margin_pct": r.get("gross_margin_pct")},
            ))
    t3 = time.time()

    results.sort(key=lambda x: x.score, reverse=True)
    info = sources.snapshot_info()
    stage = "快照层+形态确认" if confirm_patterns else "仅快照层"
    note = (f"{stage}；快照源 {info['source']}，实取 {info['fetched']} 只"
            f"（源报 {info['total']} 只）")
    if not info["complete"]:
        note += f"，缺 {info['missing']} 只，结果可能不完整"
    if info.get("note"):
        note += f"；{info['note']}"
    return {
        "total_scanned": len(all_rows),
        "matched_snapshot": len(candidates),
        "pattern_checked": len(pool),
        "pattern_errors": errors,
        "results": [
            {"code": r.code, "name": r.name, "price": r.price,
             "change_pct": r.change_pct, "patterns": r.patterns,
             "score": r.score, "detail": r.detail}
            for r in results[:limit]
        ],
        "diagnostics": {
            "skipped_conditions": skipped,
            "snapshot": info,
            "note": note,
        },
        "cost_ms": {
            "fetch_all": round((t1 - t0) * 1000),
            "fundamentals": round((t1b - t1) * 1000),
            "filter": round((t2 - t1b) * 1000),
            "patterns": round((t3 - t2) * 1000),
            "total": round((t3 - t0) * 1000),
        },
    }
