#!/usr/bin/env python3
"""P11 牙齿自检：把自建策略的判据改回**缺陷形态**，确认对应用例真的报红。

这一轮的共同点：策略照样给出买点/卖点，回测照样跑完、照样有收益曲线，
但那些点是假的 —— 递归 SMA 被换成简单均值、分母为 0 时 RSV 贴地、
"穿越"退化成"小于"于是底部天天喊买、情绪在 50 上方也敢抄底、
坑底横盘反复触发、未到期的样本混进胜率。

纪律：改前写 `.teeth-bak`；开跑预检残留；try/finally；收尾全量复检通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"
T = "backend/tests/test_strategies.py::"

TEETH = [
    (
        "M1", "通达信 SMA 被换成简单均值（动能曲线整体平移，穿越点全错）",
        "backend/app/strategies.py",
        "        prev = v if prev is None else (m * v + (n - m) * prev) / n",
        "        prev = v if prev is None else (v + (prev if out else v)) / 2",
        [T + "test_tqsma_is_recursive_not_window_mean"],
    ),
    (
        "M2", "区间为 0 时 RSV 回 0（恒价标的 KD 贴地，坑底条件天天成立）",
        "backend/app/strategies.py",
        "        out.append(50.0 if rng == 0 else (c - l) / rng * 100)",
        "        out.append(0.0 if rng == 0 else (c - l) / rng * 100)",
        [T + "test_rsv_returns_neutral_when_range_is_zero"],
    ),
    (
        "M3", "趋势拐点把「穿越」退化成「小于」（底部横盘期间每天报买点）",
        "backend/app/strategies.py",
        "        if cur < bottom <= prev and _ok_vol(vol, i):",
        "        if cur < bottom and _ok_vol(vol, i):",
        [T + "test_trend_pivot_buys_when_crossing_into_bottom"],
    ),
    (
        "M4", "趋势拐点没信号就平仓（持仓被半路清掉，回测变成打点交易）",
        "backend/app/strategies.py",
        "        if cur > top >= prev:\n            return 0.0\n"
        "        return 1.0 if ctx.get(\"shares\", 0) else 0.0",
        "        if cur > top >= prev:\n            return 0.0\n"
        "        return 0.0",
        [T + "test_trend_pivot_holds_until_top_zone"],
    ),
    (
        "M5", "零成交不过滤（僵尸标的的价格也被当成市场结论）",
        "backend/app/strategies.py",
        "    return vol[i] is None or vol[i] > 0",
        "    return True",
        [T + "test_trend_pivot_zero_volume_bars_are_skipped"],
    ),
    (
        "M6", "情绪顶底去掉「50 以下才买」（在 50 上方拐头也抄底 = 追高）",
        "backend/app/strategies.py",
        "        if a > b and a < midline and _ok_vol(vol, i):",
        "        if a > b and _ok_vol(vol, i):",
        # 咬的是"每个买点都在 50 下方"这条：单边下跌用例在变异下同样不买，
        # 拿它当锚会假绿（第一版就踩了这个坑）
        [T + "test_sentiment_buys_below_midline_only"],
    ),
    (
        "M7", "KD 极值去掉「前一根还在探底」（同一个坑反复报警）",
        "backend/app/strategies.py",
        "        up = v1 < low and v1 <= v2 and v0 > v1 and _ok_vol(vol, i)",
        "        up = v1 < low and v0 > v1 and _ok_vol(vol, i)",
        [T + "test_kd_extreme_fires_once_per_pit"],
    ),
    (
        "M8", "未到期的样本也用「至今涨幅」（拿不同时间跨度混算胜率）",
        "backend/app/strategies.py",
        "        j = i + lookahead\n        if j < len(bars) and b.close:\n"
        "            after = bars[j].close / b.close - 1",
        "        j = min(i + lookahead, len(bars) - 1)\n"
        "        if b.close:\n            after = bars[j].close / b.close - 1",
        [T + "test_events_leaves_unmatured_lookahead_null"],
    ),
    (
        "M9", "胜率把未到期的买点算进分母（近期信号系统性拖低胜率）",
        "backend/app/strategies.py",
        "    done = [r[\"after\"] for r in rows if r[\"side\"] == \"buy\" and r[\"after\"] is not None]",
        "    done = [r[\"after\"] or 0.0 for r in rows if r[\"side\"] == \"buy\"]",
        [T + "test_events_hit_rate_ignores_pending_samples"],
    ),
    (
        "M10", "RSV 窗口没填满就给值（半截窗口凑出「看起来正常」的假信号）",
        "backend/app/strategies.py",
        "        if h is None or l is None or c is None:\n            out.append(None)",
        "        if h is None or l is None or c is None:\n            out.append(50.0)",
        [T + "test_rsv_is_none_before_window_fills"],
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
