#!/usr/bin/env python3
"""P7 牙齿自检：把 P7 新增实现改回**缺陷形态**，确认对应用例真的报红。

这一轮的共同点是"不崩、只给错数字"：分位算反、归一锚点取错、季度明细不截断、
止盈用错分母、IRR 用简单年化。上线后不会有任何报错，只会让用户看到一张很自信的错图。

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
        "N1", "归一锚点取最后一天（曲线整个倒过来）",
        "backend/app/regime.py",
        '    anchor = rows[0][1] if base is None else None',
        '    anchor = rows[-1][1] if base is None else None',
        ["backend/tests/test_regime.py::test_normalize_uses_first_day"],
    ),
    (
        "N2", "分位用 < 而不是 <=（历史最高只显示 99.x%）",
        "backend/app/regime.py",
        '    n = sum(1 for x in xs if x <= v)',
        '    n = sum(1 for x in xs if x < v)',
        ["backend/tests/test_regime.py::test_percentile_counts_equal_as_below"],
    ),
    (
        "N3", "分位放弃样本门槛，三个点也算十年分位",
        "backend/app/regime.py",
        '    if len(xs) < MIN_SAMPLES or v is None or not math.isfinite(v):',
        '    if v is None or not math.isfinite(v):',
        ["backend/tests/test_regime.py::test_percentile_refuses_short_sample"],
    ),
    (
        "N4", "触发点不去重（一次探底算成十次）",
        "backend/app/regime.py",
        '        if on and i - last >= COOLDOWN:',
        '        if on:',
        ["backend/tests/test_regime.py::test_dedupe_merges_signals_within_cooldown"],
    ),
    (
        "N5", "滚动收益不做年化（直接给区间涨幅）",
        "backend/app/regime.py",
        '            out.append((rows[i][0], (p1 / p0) ** (TRADING_DAYS / window) - 1))',
        '            out.append((rows[i][0], p1 / p0 - 1))',
        ["backend/tests/test_regime.py::test_rolling_annualized_is_geometric"],
    ),
    (
        "N6", "4433 结果按收益升序（最差的排最前）",
        "backend/app/funds.py",
        '    passed.sort(key=lambda x: (x["ret_1y"] if x.get("ret_1y") is not None else -9.0),\n'
        '                reverse=True)',
        '    passed.sort(key=lambda x: x.get("ret_1y") or -9)',
        ["backend/tests/test_funds.py::test_screen_4433_sorts_by_one_year_return"],
    ),
    (
        "N7", "份额折算当成分红（算出 47% 股息率）",
        "backend/app/funds.py",
        '            "kind": "split" if ratio > 0.3 else "cash",',
        '            "kind": "cash",',
        ["backend/tests/test_funds.py::test_dividend_split_is_not_counted_as_cash"],
    ),
    (
        "N8", "季度明细不截断（覆盖率算成 110%）",
        "backend/app/funds.py",
        '        if rows and rank <= rows[-1]["rank"]:\n            break',
        '        if False:\n            break',
        ["backend/tests/test_funds.py::"
         "test_holdings_detail_truncates_at_quarter_reset"],
    ),
    (
        "N9", "债券明细不截断到 10 条（上屏 31 条）",
        "backend/app/funds.py",
        '    bonds = bonds[:10]',
        '    bonds = bonds',
        ["backend/tests/test_funds.py::test_holdings_detail_caps_bonds_at_ten"],
    ),
    (
        "N10", "定投年化用总收益率冒充 IRR",
        "backend/app/funds.py",
        '    irr = _xirr(flows)',
        '    irr = (pnl / invested) if invested else None',
        ["backend/tests/test_funds.py::test_dca_irr_is_money_weighted"],
    ),
    (
        "N11", "多基金对比不裁剪共同交易日",
        "backend/app/funds.py",
        '        common = set.intersection(*[set(dt for dt, _ in v) for v in raw.values()])',
        '        common = set().union(*[set(dt for dt, _ in v) for v in raw.values()])',
        ["backend/tests/test_funds.py::test_compare_needs_common_dates"],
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
