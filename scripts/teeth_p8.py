#!/usr/bin/env python3
"""P8 牙齿自检：把分时兜底与回测对比改回**缺陷形态**，确认对应用例真的报红。

这一轮的共同点仍然是"不崩、只给错数据"：分时只剩一家源、腾讯累计量当增量、
新浪股当手、空结果当成功、8 个策略各拉一次日K、参数只回传半张表、排序反了。
上线后没有任何报错，只会让用户看到一张很自信的错图或一张不可比的对比表。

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
        "M1", "分时只留东财一家（源故障即整块空白）",
        "backend/app/sources.py",
        '    for name, fn in (("eastmoney", _minute_eastmoney),\n'
        '                     ("tencent", _minute_tencent),\n'
        '                     ("sina", _minute_sina)):',
        '    for name, fn in (("eastmoney", _minute_eastmoney),):',
        ["backend/tests/test_minute.py::test_minute_fallback_order",
         "backend/tests/test_minute.py::test_minute_reaches_sina_when_first_two_down"],
    ),
    (
        "M2", "腾讯累计量当增量（量柱一路单调变高）",
        "backend/app/sources.py",
        '        vol = None if cum_vol is None else max(0.0, cum_vol - prev_vol)',
        '        vol = cum_vol',
        ["backend/tests/test_minute.py::test_minute_tencent_volume_is_incremental"],
    ),
    (
        "M3", "新浪股不折成手（量柱差 100 倍）",
        "backend/app/sources.py",
        '                    "volume": None if v is None else round(v / 100, 2),',
        '                    "volume": v,',
        ["backend/tests/test_minute.py::test_minute_sina_shares_converted_to_lots"],
    ),
    (
        "M4", "空结果算成功（不再往下兜底）",
        "backend/app/sources.py",
        '        if rows:\n            return rows, name\n'
        '        errors.append(f"[{name}] 分时为空")',
        '        if rows is not None:\n            return rows, name\n'
        '        errors.append(f"[{name}] 分时为空")',
        ["backend/tests/test_minute.py::test_minute_empty_result_falls_through"],
    ),
    (
        "M5", "回测对比不回传完整参数（只回传用户给的那半张）",
        "backend/app/main.py",
        '        base = dict(STRATEGIES[key].get("params") or {})\n'
        '        base.update(req.params.get(key) or {})',
        '        base = dict(req.params.get(key) or {})',
        ["backend/tests/test_backtest_batch.py::"
         "test_batch_params_merge_with_defaults"],
    ),
    (
        "M6", "横向对比按收益升序（最差的排最前）",
        "backend/app/main.py",
        '    rows.sort(key=_rank, reverse=True)',
        '    rows.sort(key=_rank)',
        ["backend/tests/test_backtest_batch.py::"
         "test_batch_sorts_by_total_return_desc"],
    ),
    (
        "M7", "单个策略抛错拖垮整张对比表",
        "backend/app/main.py",
        '        except (ValueError, TypeError) as e:',
        '        except ZeroDivisionError as e:',
        ["backend/tests/test_backtest_batch.py::"
         "test_batch_one_broken_strategy_does_not_kill_the_rest"],
    ),
    (
        "M8", "指数只留东财一家（源故障即整条指数栏消失）",
        "backend/app/sources.py",
        '    for name, fn in (("eastmoney", _indices_eastmoney),\n'
        '                     ("tencent", _indices_tencent)):',
        '    for name, fn in (("eastmoney", _indices_eastmoney),):',
        ["backend/tests/test_indices.py::test_indices_falls_back_to_tencent"],
    ),
    (
        "M9", "腾讯成交额万元当元（两市成交看着像休市）",
        "backend/app/sources.py",
        '                    "amount": None if _num(p[37]) is None else _num(p[37]) * 1e4})',
        '                    "amount": _num(p[37])})',
        ["backend/tests/test_indices.py::"
         "test_indices_tencent_parses_and_converts_amount"],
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
