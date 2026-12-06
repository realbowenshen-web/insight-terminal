#!/usr/bin/env python3
"""P6 牙齿自检：把每一处关键实现改回**缺陷形态**，确认对应用例真的报红。

为什么必须做：用例全绿不等于有用例 —— 断言可能恰好没覆盖到那行。
这轮要咬住的都是"不崩、只给错数字"的地方（复权口径、ERP 单位、空缺伪装 0、
无价标的丢字段），它们上线后不会有任何报错，只会让用户做出错误决定。

纪律（血证 2026-10-05：脚本被 SIGTERM 后变异残留在源码树）：
  1. 每个文件改之前先把原文写盘 `.teeth-bak`；
  2. 开跑前**预检残留**并自动还原（幂等可重入）；
  3. 严丝合缝 try/finally；
  4. 收尾**全量复检**（单测必须全绿、源码必须与备份逐字节一致），通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"

#: 每颗牙：(编号, 说明, 文件, 原文锚点, 变异后, 必须报红的用例)
TEETH = [
    (
        "M1", "market_of_code 退回私有前缀表（漏 5→上海）",
        "backend/app/sources.py",
        '    return parse_symbol((code or "").strip())[1]',
        '    c = (code or "").strip()\n'
        '    if c.startswith(("6", "9")):\n'
        '        return "sh"\n'
        '    if c.startswith("4"):\n'
        '        return "bj"\n'
        '    return "sz"',
        ["backend/tests/test_instrument.py::test_market_of_code_matches_parse_symbol"],
    ),
    (
        "M2", "classify_kind 不再识别 sh000xxx 指数",
        "backend/app/sources.py",
        '        if code.startswith("000"):\n            return KIND_INDEX\n',
        '        if False:\n            return KIND_INDEX\n',
        ["backend/tests/test_instrument.py::test_instrument_key_keeps_three_000001_apart"],
    ),
    (
        "M3", "_clean_name 不清洗东财对齐空格",
        "backend/app/sources.py",
        '    if any("\\u4e00" <= ch <= "\\u9fff" for ch in s):\n'
        '        return s.replace(" ", "").replace("\\u3000", "")\n',
        '    if False:\n'
        '        return s.replace(" ", "").replace("\\u3000", "")\n',
        ["backend/tests/test_instrument.py::test_clean_name_strips_alignment_spaces"],
    ),
    (
        "M4", "fund_list 放弃截断检查，给半份名录",
        "backend/app/funds.py",
        "    if len(rows) < 1000:",
        "    if False:",
        ["backend/tests/test_instrument.py::test_fund_list_truncated_is_an_error"],
    ),
    (
        "M5", "净值不复权，直接拿单位净值当 adj",
        "backend/app/funds.py",
        "        if i > 0 and ret is not None:\n            adj *= (1 + ret)",
        "        if False:\n            adj *= (1 + ret)",
        ["backend/tests/test_funds.py::test_adj_compounds_daily_returns_not_unit_nav",
         "backend/tests/test_funds.py::test_metrics_use_adj_basis"],
    ),
    (
        "M6", "ERP 不把国债百分数换算成小数",
        "backend/app/valuation.py",
        "    ten = None if ten_pct is None else ten_pct / 100",
        "    ten = ten_pct",
        ["backend/tests/test_analytics.py::"
         "test_equity_bond_spread_divides_percent_by_100"],
    ),
    (
        "M7", "分位放弃样本门槛，20 个点也算五年分位",
        "backend/app/valuation.py",
        "    if len(vals) < MIN_SAMPLES:\n        return None",
        "    if False:\n        return None",
        ["backend/tests/test_analytics.py::test_pct_rank_requires_enough_samples"],
    ),
    (
        "M8", "北向把 status==3（未更新）当成真实零流入",
        "backend/app/flow.py",
        "            status == 3                                   # 休市/未开盘",
        "            False",
        ["backend/tests/test_portfolio.py::"
         "test_northbound_status3_is_pending_and_net_is_none"],
    ),
    (
        "M9", "基金排行空行集伪装成「没有基金」",
        "backend/app/funds.py",
        '        raise SourceError("eastmoney_fund", '
        '"排行返回空行集（源异常或该分类无数据）")',
        "        return []",
        ["backend/tests/test_funds.py::test_rank_empty_payload_is_error_not_empty_list"],
    ),
    (
        "M10", "无价标的丢掉 weight 字段（前端遍历 KeyError）",
        "backend/app/portfolio.py",
        '    for p in unpriced:\n        p["weight"] = None',
        '    for p in unpriced:\n        pass',
        ["backend/tests/test_portfolio.py::test_unpriced_holding_is_kept_and_named"],
    ),
    (
        "M11", "龙虎榜不做最新交易日过滤（历史极值冒充当日）",
        "backend/app/flow.py",
        '                   filter_=f"(TRADE_DATE=\'{date}\')", size=limit,',
        "                   filter_=None, size=limit,",
        ["backend/tests/test_portfolio.py::test_billboard_uses_latest_trade_date"],
    ),
    (
        "M12", "资金流降级到新浪后把缺失的大/中/小单补成 0",
        "backend/app/flow.py",
        '            "large": None, "medium": None, "small": None,',
        '            "large": 0.0, "medium": 0.0, "small": 0.0,',
        ["backend/tests/test_flow.py::test_sina_missing_breakdown_is_none_not_zero"],
    ),
    (
        "M13", "资金流字段名退回 xlarge/mid（前端 super/medium 恒空）",
        "backend/app/flow.py",
        '            "large": _n(p[4]), "super": _n(p[5]),',
        '            "large": _n(p[4]), "xlarge": _n(p[5]),',
        ["backend/tests/test_flow.py::test_eastmoney_field_names_match_frontend_contract"],
    ),
    (
        "M14", "资金流两源都失败时返回空行集（伪装成「今天没有流入」）",
        "backend/app/flow.py",
        '        raise SourceError("eastmoney+sina", "资金流取不到：" + "；".join(errs)) from None',
        '        return {"rows": [], "days": 0, "main_total": 0.0, "source": None}',
        ["backend/tests/test_flow.py::test_both_sources_dead_raises_not_empty"],
    ),
    (
        "M15", "资金流熔断失效（降级期每次仍白等 3 次重试）",
        "backend/app/flow.py",
        "    if time.monotonic() >= _FFLOW_DOWN_UNTIL:",
        "    if True:",
        ["backend/tests/test_flow.py::test_breaker_skips_retry_after_failure_but_expires"],
    ),
    (
        "M16", "基准缺失日补 0（基准曲线砸出 -100% 的坑）",
        "backend/app/portfolio.py",
        "        filled.append(last)",
        "        filled.append(level.get(d, 0.0))",
        ["backend/tests/test_portfolio.py::test_benchmark_forward_fills_missing_days"],
    ),
    (
        "M17", "基准取不到时给一条空曲线（伪装成「市场没动」）",
        "backend/app/portfolio.py",
        '        return {**base, "error": str(e)}',
        '        return {**base, "curve": [], "return": 0.0, "excess": 0.0}',
        ["backend/tests/test_portfolio.py::test_benchmark_failure_is_explicit_not_flat_line"],
    ),
    (
        "M18", "sortTypes 只发一个方向（多字段排序直接整块报废）",
        "backend/app/flow.py",
        '        params["sortTypes"] = ",".join([str(order)] * n_cols)',
        '        params["sortTypes"] = str(order)',
        ["backend/tests/test_flow.py::test_dc_get_expands_sort_types_per_column"],
    ),
    (
        "M19", "十大股东不筛最新一期（几个季度混排，用户误读成减持）",
        "backend/app/flow.py",
        '        if latest and r.get("END_DATE") != latest:\n            continue',
        '        if False:\n            continue',
        ["backend/tests/test_flow.py::test_holders_only_latest_period_and_flags_national_team"],
    ),
    (
        "M20", "相关系数只判「方差绝对为 0」（恒定序列被报成 1.00）",
        "backend/app/analytics.py",
        "    if sx <= max((abs(v) for v in xs), default=0.0) * 1e-12:\n"
        "        return None\n"
        "    if sy <= max((abs(v) for v in ys), default=0.0) * 1e-12:\n"
        "        return None",
        "    pass",
        ["backend/tests/test_analytics.py::test_constant_series_has_undefined_correlation"],
    ),
]


def _restore_all() -> None:
    """预检/收尾：任何残留备份都还原回源码。"""
    for bak in ROOT.rglob(f"*{BAK}"):
        src = Path(str(bak)[: -len(BAK)])
        src.write_text(bak.read_text(encoding="utf-8"), encoding="utf-8")
        bak.unlink()
        print(f"  [还原残留] {src.relative_to(ROOT)}")


def _run(nodes: list[str]) -> tuple[int, str]:
    p = subprocess.run([str(PY), "-m", "pytest", *nodes, "-q", "-x",
                        "--no-header", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr)


def main() -> int:
    _restore_all()
    failures: list[str] = []
    for code, desc, rel, old, new, nodes in TEETH:
        path = ROOT / rel
        src = path.read_text(encoding="utf-8")
        if src.count(old) != 1:
            # 锚点必须唯一命中。命中 0 次或多次都说明变异会静默跳过 ——
            # 那比"牙齿咬不住"更危险：脚本会打印"通过"，其实是根本没改。
            failures.append(f"{code} ANCHOR-FAIL（命中 {src.count(old)} 次）{rel}")
            continue
        bak = Path(str(path) + BAK)
        bak.write_text(src, encoding="utf-8")
        try:
            path.write_text(src.replace(old, new), encoding="utf-8")
            rc, out = _run(nodes)
            if rc == 0:
                failures.append(f"{code} 变异未被发现（用例没咬住）：{desc}")
            else:
                last = [ln for ln in out.strip().splitlines() if "passed" in ln
                        or "failed" in ln or "error" in ln]
                print(f"  ✓ {code} 咬住：{desc}  [{last[-1] if last else 'red'}]")
        finally:
            # 从磁盘备份还原，不依赖"本进程内存里的原文"
            path.write_text(bak.read_text(encoding="utf-8"), encoding="utf-8")
            if path.read_text(encoding="utf-8") != src:
                failures.append(f"{code} 还原失败：{rel}")
            bak.unlink()

    print("\n收尾全量复检…")
    rc, out = _run(["backend/tests"])
    tail = [ln for ln in out.strip().splitlines() if "passed" in ln or "failed" in ln]
    print("  " + (tail[-1] if tail else out.strip()[-200:]))
    if rc != 0:
        failures.append("收尾全量复检未通过")

    if failures:
        print("\n牙齿自检失败：")
        for f in failures:
            print("  ✗ " + f)
        return 1
    print(f"\n牙齿自检通过：{len(TEETH)}/{len(TEETH)} 全部咬住")
    return 0


if __name__ == "__main__":
    sys.exit(main())
