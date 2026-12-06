#!/usr/bin/env python3
"""P9 牙齿自检：把财报口径与选股联动改回**缺陷形态**，确认对应用例真的报红。

这一轮的共同点还是"不崩、只给错结论"：ROE 多乘 100、只翻第一页、
拿刚开闸的报告期当筛选口径、财报源挂了静默放过、降级不标注、
未披露补 0、两个端点键集合漂移、空数组当"没有财报"。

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
        "M1", "百分数再乘 100（ROE 24% 变 2447%）",
        "backend/app/fundamentals.py",
        '        "roe_pct": _r4(r.get("ROEJQ")),',
        '        "roe_pct": (lambda v: None if v is None else v * 100)(_r4(r.get("ROEJQ"))),',
        ["backend/tests/test_fundamentals.py::test_pct_fields_are_not_rescaled"],
    ),
    (
        "M2", "只翻第一页（「最高 ROE」其实只是前 500 只里最高）",
        "backend/app/fundamentals.py",
        '        if page >= pages or not batch:\n            break',
        '        if True:\n            break',
        ["backend/tests/test_fundamentals.py::"
         "test_performance_snapshot_pages_through_all"],
    ),
    (
        "M3", "不退档报告期（4 月拿只有 12 家披露的 3-31 当筛选口径）",
        "backend/app/fundamentals.py",
        '        if n >= MIN_COVERAGE:\n            return p',
        '        if True:\n            return p',
        ["backend/tests/test_fundamentals.py::"
         "test_pick_period_skips_barely_disclosed_period"],
    ),
    (
        "M4", "财报源挂了静默放过（用户勾 ROE≥15 却收到全市场）",
        "backend/app/scanner.py",
        '        perf = fundamentals.fetch_performance_snapshot()',
        '        try:\n'
        '            perf = fundamentals.fetch_performance_snapshot()\n'
        '        except sources.SourceError:\n'
        '            perf = {"rows": {}, "period": None, "truncated": False,\n'
        '                    "pages": 1, "pages_fetched": 1}',
        ["backend/tests/test_fundamentals.py::"
         "test_scan_fails_loudly_when_fundamentals_unavailable"],
    ),
    (
        "M5", "降级口径不标注（扣非/负债率静默变「取不到」）",
        "backend/app/fundamentals.py",
        '            source, degraded = "eastmoney-datacenter", True',
        '            source, degraded = "eastmoney-datacenter", False',
        ["backend/tests/test_fundamentals.py::"
         "test_falls_back_to_datacenter_and_marks_degraded"],
    ),
    (
        "M6", "未披露该期补 0（「ROE 恰好为零」混进低估值结果）",
        "backend/app/fundamentals.py",
        '            for k in ATTACH_FIELDS:\n                r[k] = None',
        '            for k in ATTACH_FIELDS:\n                r[k] = 0.0',
        ["backend/tests/test_fundamentals.py::test_attach_missing_is_none_not_zero"],
    ),
    (
        "M7", "两个端点键集合漂移（降级时 KeyError 或读成「取不到」）",
        "backend/app/fundamentals.py",
        '        "debt_ratio_pct": None,\n        "eps": eps,',
        '        "debt_ratio": None,\n        "eps": eps,',
        ["backend/tests/test_fundamentals.py::test_both_mappers_share_one_key_shape"],
    ),
    (
        "M8", "pageSize 按 1000 要（源硬顶 500，翻页数算错）",
        "backend/app/fundamentals.py",
        '            "pageSize": PAGE_SIZE,',
        '            "pageSize": 1000,',
        ["backend/tests/test_fundamentals.py::"
         "test_performance_snapshot_caps_page_size_at_500"],
    ),
    (
        "M9", "空数组算「没有财报」（不报错，界面读成没出过财报）",
        "backend/app/fundamentals.py",
        '        raise SourceError("eastmoney", "该标的没有财务数据（指数/基金不适用）")',
        '        return []',
        ["backend/tests/test_fundamentals.py::test_empty_rows_is_a_source_error"],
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
