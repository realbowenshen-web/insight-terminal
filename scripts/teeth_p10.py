#!/usr/bin/env python3
"""P10 牙齿自检：把交易账本的核算改回**缺陷形态**，确认对应用例真的报红。

这一轮的共同点：算得出数、看着也像那么回事，但数本身是错的 ——
FIFO 冒充加权平均、收益率被加仓稀释、超卖变负持仓、没有价补 0、
把买入当亏损、两本账混算、拿有价的那半当总盈亏。

纪律：改前写 `.teeth-bak`；开跑预检残留；try/finally；收尾全量复检通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"

TEETH = [
    (
        "M1", "卖出结转用第一笔成本（FIFO 冒充加权平均，用户对不上账单）",
        "backend/app/journal.py",
        '        avg = (p["cost_total"] / p["shares"]) if p["shares"] else 0.0',
        '        avg = (p["cost_total"] / p["shares"]) if p["shares"] else 0.0\n'
        '        avg = round(avg * 0.66, 4)      # 假装这笔是最早那批便宜货',
        ["backend/tests/test_journal.py::test_moving_average_cost_not_fifo"],
    ),
    (
        "M2", "卖出费用不从收入里扣（每笔平仓都少算一次手续费）",
        "backend/app/journal.py",
        '        proceeds = amt - t["fee"]',
        '        proceeds = amt',
        ["backend/tests/test_journal.py::test_sell_fee_reduces_realized_pnl"],
    ),
    (
        "M3", "超卖不拦（持仓变负数，之后市值与曲线全歪）",
        "backend/app/journal.py",
        '        if t["shares"] > p["shares"] + _EPS:',
        '        if False:',
        ["backend/tests/test_journal.py::test_oversell_is_rejected_and_says_gap"],
    ),
    (
        "M4", "TWR 不剔除资金流（加仓当天被记成一次暴涨）",
        "backend/app/journal.py",
        '            r = (mv - prev_mv - cf) / prev_mv',
        '            r = (mv - prev_mv) / prev_mv',
        ["backend/tests/test_journal.py::test_twr_ignores_deposit_size"],
    ),
    (
        "M5", "取不到价按 0 算（曲线凭空造出一次假暴跌）",
        "backend/app/journal.py",
        '                px = last_price.get(k)\n                if px is None:\n'
        '                    missing.append(f"{k[1]}{k[0]}")\n                    continue',
        '                px = 0.0',
        ["backend/tests/test_journal.py::"
         "test_buy_day_without_kline_does_not_fake_a_drop"],
    ),
    (
        "M6", "不拿成交价当价格锚（买入当天无K线 ⇒ 买入被记成亏损）",
        "backend/app/journal.py",
        '                last_price[k] = t["price"]',
        '                pass',
        ["backend/tests/test_journal.py::"
         "test_buy_day_without_kline_does_not_fake_a_drop"],
    ),
    (
        "M7", "盈亏比无亏损笔时编成 0（「没输过」被读成「很差」）",
        "backend/app/journal.py",
        '    if lose <= 0:\n        return None',
        '    if lose <= 0:\n        return 0.0',
        ["backend/tests/test_journal.py::test_profit_factor_none_when_no_losing_trade"],
    ),
    (
        "M8", "总收益率分母用净投入（清仓后收益率飙到天上/变负）",
        "backend/app/journal.py",
        '            "total_pnl_pct": (total / gross_buys)\n'
        '                             if total is not None and gross_buys else None,',
        '            "total_pnl_pct": (total / invested)\n'
        '                             if total is not None and invested else None,',
        ["backend/tests/test_journal.py::"
         "test_total_pnl_pct_denominator_is_gross_buys"],
    ),
    (
        "M9", "两本账不隔离（模拟盘收益污染实盘胜率）",
        "backend/app/journal.py",
        '            "FROM trade_log WHERE book=? ORDER BY trade_date, id", [book]',
        '            "FROM trade_log WHERE ? IS NOT NULL ORDER BY trade_date, id", [book]',
        ["backend/tests/test_journal.py::test_books_are_isolated"],
    ),
    (
        "M10", "总盈亏用「有价的那半」求和（少算一块，看着像没怎么亏）",
        "backend/app/journal.py",
        '    complete = len(priced) == len(positions)',
        '    complete = True',
        ["backend/tests/test_journal.py::test_partial_pricing_withholds_total_pnl"],
    ),
    (
        "M11", "搜狐历史倒序直接用（十年分位算反，通道线上下颠倒）",
        "backend/app/regime.py",
        '    if not out:\n        raise RegimeError(f"搜狐历史无 {sym} 数据")\n'
        '    return sorted(out.items())',
        '    if not out:\n        raise RegimeError(f"搜狐历史无 {sym} 数据")\n'
        '    return list(out.items())',
        ["backend/tests/test_regime.py::"
         "test_sohu_full_parses_descending_rows_to_ascending"],
    ),
    (
        "M12", "长历史兜底吞掉第一家原因（只报最后一家，排障时误导）",
        "backend/app/regime.py",
        '            errors.append(f"{name}：{e}")\n'
        '    raise RegimeError("；".join(errors))',
        '            errors = [f"{name}：{e}"]\n'
        '    raise RegimeError("；".join(errors))',
        ["backend/tests/test_regime.py::test_long_daily_reports_both_failures"],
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
