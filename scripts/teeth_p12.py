#!/usr/bin/env python3
"""P12 牙齿自检：把分红/送转/对账单导入改回**缺陷形态**，确认用例真的报红。

这一轮的共同点：账本照样有总盈亏、曲线照样画得出来，但那些数是错的 ——
分红被摊进成本（赚了多少偏小）、分红在曲线里不入收益（除息日凭空跌一次）、
送转份额不增加（除权日市值归零）、导入时方向歧义靠猜、一行坏数据干掉
整张对账单、行数上限失效。

纪律：改前写 `.teeth-bak`；开跑预检残留；try/finally；收尾全量复检通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"
T = "backend/tests/test_journal.py::"
J = "backend/app/journal.py"
L = "backend/tests/test_backtest_rules.py::"
B = "backend/app/backtest.py"
R = "backend/app/regime.py"
RT = "backend/tests/test_regime.py::"

TEETH = [
    (
        "J1", "分红被当成成本回冲（成本降了，已实现收益整块丢掉）",
        J,
        '            p["dividend"] += amt - t["fee"]\n            continue',
        '            p["cost_total"] -= amt - t["fee"]\n            continue',
        [T + "test_dividend_counts_as_income_not_cost_reduction"],
    ),
    (
        "J2", "分红不进已实现（长持高股息标的的收益被系统性低估）",
        J,
        "    realized = realized_trade + dividend_income",
        "    realized = realized_trade",
        [T + "test_dividend_counts_as_income_not_cost_reduction"],
    ),
    (
        "J3", "分红当成入金而不是收益（除息日曲线多跌一次）",
        J,
        '                cf -= (amt - t["fee"])\n\n        mv = 0.0',
        '                cf += (amt - t["fee"])\n\n        mv = 0.0',
        [T + "test_dividend_is_return_not_deposit_in_twr"],
    ),
    (
        "J4", "送转不增加份额（除权后市值凭空腰斩）",
        J,
        '            p["shares"] += t["shares"]\n            continue',
        "            continue",
        [T + "test_split_increases_shares_and_dilutes_cost"],
    ),
    (
        "J5", "送转在曲线里被当成卖出（份额清零，除权日市值归零）",
        J,
        '                    held[k] = held.get(k, 0.0) + t["shares"]',
        '                    held[k] = held.get(k, 0.0) - t["shares"]',
        [T + "test_split_keeps_market_value_flat_in_curve"],
    ),
    (
        "J6", "方向有歧义时猜第一个（「申购赎回」被当成买入，方向反了）",
        J,
        '    if len(hits) > 1:\n'
        "        raise JournalError(f\"方向「{raw}」同时像 {'/'.join(hits)}，请拆成明确的一行\")\n",
        "",
        [T + "test_import_reports_bad_rows_without_aborting"],
    ),
    (
        "J7", "分红份额不校验（按 300 份给 100 份的持仓分红，凭空多拿钱）",
        J,
        '            if t["shares"] - p["shares"] > _EPS:',
        "            if False:",
        [T + "test_dividend_shares_cannot_exceed_holding"],
    ),
    (
        "J8", "一行坏数据干掉整张对账单（用户只能手工删完再导）",
        J,
        '            bad.append({"line": lineno, "reason": str(e), "raw": delim.join(cells)})',
        "            raise",
        [T + "test_import_reports_bad_rows_without_aborting"],
    ),
    (
        "J9", "行数上限失效（逐行入库卡到十几秒，用户以为程序死了）",
        J,
        "    if len(rows) > limit:",
        "    if False:",
        [T + "test_import_caps_row_count"],
    ),
    (
        "J10", "按权重下单时把\"一手成本\"当所需本金（用户照数字改完仍零成交）",
        B,
        "                                need = math.ceil(need / 100.0) * 100 + 100",
        "                                need = lot",
        [L + "test_lot_cash_needed_actually_unblocks_a_trade"],
    ),
    (
        "J11", "中证官网失败不重试（单次抖动就让风格轮动整块空白）",
        R,
        "    for _ in range(2):",
        "    for _ in range(1):",
        [RT + "test_csi_full_retries_once_before_giving_up"],
    ),
    (
        "J12", "红利指数没有跨厂商兜底（中证官网一挂，风格轮动整块消失）",
        R,
        '            div = _long_daily("000922", "sh", "2016-01-01")',
        "            raise e",
        [RT + "test_style_rotation_falls_back_to_tencent_when_csi_is_down"],
    ),
    (
        "J13", "所需本金取最小（点一次还差一点，用户在加钱循环里打转）",
        B,
        "                                                   else max(lot_cash_needed, need))",
        "                                                   else min(lot_cash_needed, need))",
        [L + "test_lot_cash_needed_unblocks_every_signal_not_just_the_cheapest"],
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
