#!/usr/bin/env python3
"""P13 牙齿自检：把「数据对不对」改成**缺陷形态**，确认用例真的报红。

这一轮的共同点与上一轮一样：界面照样有数、图表照样画得出来，但读法是错的 ——
两融占比被乘了 100（0.76% 显示成 76%）、非两融标的被判成"有数据"、
周转天数在小数上放大 8 倍被当成造假信号、行业权重不除 100（88.4 而不是 0.884）、
申购费用乘法（1 万 × 0.15% = 15.00 而不是 14.98）、
盘中测算行情挂了当成 0%（看起来像"今天没涨没跌"）、QDII 持仓认不出表格整块空白。

纪律：改前写 `.teeth-bak`；开跑预检残留；try/finally；收尾全量复检通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"

M = "backend/app/margin.py"
MT = "backend/tests/test_margin.py::"
Q = "backend/app/quality.py"
QT = "backend/tests/test_quality.py::"
F = "backend/app/funds.py"
FT = "backend/tests/test_funds.py::"
D = "backend/app/fundamentals.py"
DT = "backend/tests/test_fundamentals.py::"
S = "backend/app/sources.py"

TEETH = [
    (
        "K1", "两融占流通市值被乘 100（0.76% 显示成 76%）",
        M,
        '"fin_balance_pct_cap": _num(r.get("RZYEZB")),',
        '"fin_balance_pct_cap": (_num(r.get("RZYEZB")) or 0) * 100,',
        [MT + "test_maps_source_fields_without_rescaling"],
    ),
    (
        "K2", "非两融标的被判成「有数据」（用户以为该股没有杠杆资金）",
        M,
        '            "code": code, "market": market, "applicable": False,',
        '            "code": code, "market": market, "applicable": True,',
        [MT + "test_empty_result_means_not_a_margin_target"],
    ),
    (
        "K3", "连续天数把 0 算进买入（「连买 6 天」变成假话）",
        M,
        "        if (v > 0 and sign > 0) or (v < 0 and sign < 0):",
        "        if (v >= 0 and sign > 0) or (v < 0 and sign < 0):",
        [MT + "test_streak_counts_consecutive_days_only"],
    ),
    (
        "K4", "拿上一期当去年同期（毛利率同比变成环比，季节性毁掉判据）",
        Q,
        "    for row in periods:\n"
        '        if row.get("period") == target:\n'
        "            return row\n"
        "    return None",
        "    return periods[1] if len(periods) > 1 else None",
        [QT + "test_year_ago_must_be_same_period_not_previous_quarter"],
    ),
    (
        "K5", "周转天数没有下限门槛（0.4 天同比 8 倍被当成放宽信用）",
        Q,
        "    if cur < floor:",
        "    if False:",
        [QT + "test_days_ratio_on_tiny_base_is_not_a_signal"],
    ),
    (
        "K6", "金融业也套用资产负债率判据（银行永久一条红旗）",
        Q,
        '        flags.append(_na("debt", "资产负债率", "金融业负债率口径不同，不参与该判据"))',
        '        flags.append(_flag("debt", "资产负债率", "red", f"资产负债率 {debt:.0f}%", debt))',
        [QT + "test_financial_industry_skips_cash_and_debt_rules"],
    ),
    (
        "K7", "缺失字段当正常（降级源也能「通过」全部判据）",
        Q,
        '        flags.append(_na("profit_quality", "利润构成", "该期没有扣非口径（降级源不提供）"))',
        '        flags.append(_flag("profit_quality", "利润构成", "ok", "无扣非口径"))',
        [QT + "test_degraded_source_yields_na_not_ok"],
    ),
    (
        "K8", "行业权重不除 100（88.4 而非 0.884，与持仓面板差 100 倍）",
        F,
        '"weight": _pct(_f(x.get("ZJZBL"))),',
        '"weight": _f(x.get("ZJZBL")),',
        [FT + "test_industry_weights_are_decimals_and_change_is_pp"],
    ),
    (
        "K9", "债券基金的空行业配置被判成「适用」（界面上像配了 0 个行业）",
        F,
        '            "code": code, "applicable": False,\n'
        '            "reason": "该基金不披露行业配置（债券/货币类基金无此口径）",',
        '            "code": code, "applicable": True,\n'
        '            "reason": "该基金不披露行业配置（债券/货币类基金无此口径）",',
        [FT + "test_bond_fund_industry_is_not_applicable"],
    ),
    (
        "K10", "申购费用乘法（1 万 × 0.15% = 15.00，源方公式是 14.98）",
        F,
        "            fee = amt - amt / (1 + rate / 100)",
        "            fee = amt * rate / 100",
        [FT + "test_purchase_fee_uses_source_formula_not_multiplication"],
    ),
    (
        "K11", "费率段落标题要求紧接 </label>（赎回段被吞进申购段）",
        F,
        '_FEE_SECTION = re.compile(r\'<label class="left">(认购费率|申购费率|赎回费率)\')',
        '_FEE_SECTION = re.compile(r\'<label class="left">(认购费率|申购费率|赎回费率)</label>\')',
        [FT + "test_fee_page_parses_three_sections"],
    ),
    (
        "K12", "行情挂了把缺失当 0（估算恒等于 0%，看着像今天没涨跌）",
        F,
        "        part = None if (chg is None or not w) else w * chg / 100",
        "        part = None if not w else (chg or 0) * w / 100",
        [FT + "test_quote_failure_does_not_become_zero"],
    ),
    (
        "K13", "QDII 持仓表认不出（境外标的整块空白）",
        F,
        "    if not rows:\n"
        "        # A 股表格一行都没匹配上时才走境外口径",
        "    if False:\n"
        "        # A 股表格一行都没匹配上时才走境外口径",
        [FT + "test_holdings_detail_parses_qdii_table"],
    ),
    (
        "K14", "覆盖度把没报价的也算进去（估算的可靠性被高估）",
        F,
        "        if part is not None:\n"
        "            covered_w += w\n"
        "            weighted += part",
        "        if part is not None:\n"
        "            weighted += part\n"
        "        covered_w += w",
        [FT + "test_weighted_change_and_coverage"],
    ),
    (
        "K15", "预告同比再乘 100（+15.44% 变成 +1544%）",
        D,
        '"yoy_lower_pct": _r4(r.get("ADD_AMP_LOWER")),',
        '"yoy_lower_pct": (_r4(r.get("ADD_AMP_LOWER")) or 0) * 100,',
        [DT + "test_forecast_keeps_percent_as_percent"],
    ),
    (
        "K16", "预告或快报单边失败就整块报错（另一块明明取到了）",
        D,
        "    if errors and len(errors) == 2:",
        "    if errors:",
        [DT + "test_one_side_failure_keeps_the_other"],
    ),
    (
        "K17", "不分档的费率原样透出（界面出现「--- | 0.00%」，看着像解析失败）",
        F,
        '                row["label"] = "不分档"\n'
        '                row["flat"] = True',
        '                row["flat"] = False',
        [FT + "test_flat_fee_row_is_not_a_placeholder"],
    ),
    (
        "K18", "不校验 success（报表配置写错被读成「这只票没有两融」）",
        S,
        '    if data.get("success") is False:',
        "    if False:",
        [MT + "test_source_rejection_is_not_an_empty_set"],
    ),
    (
        "K19", "只有认购阶梯的场内 ETF 被判成「未披露」（3 档费率整块丢掉）",
        F,
        '        "applicable": bool(purchase or subscribe or redeem),',
        '        "applicable": bool(purchase or redeem),',
        [FT + "test_subscribe_only_fund_is_applicable"],
    ),
]


def _restore_all() -> None:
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
