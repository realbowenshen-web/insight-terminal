#!/usr/bin/env python3
"""P14 牙齿自检：逐笔 / 期权 / 多标的回测的「不崩但结论错」变异。

共同点：界面照样有数、表照样画得出来，但读法错了会误导判断 ——
逐笔金额少乘 100（少两个数量级）、科创板也估金额（拿错数去和龙虎榜对账）、
期权价格用同一个除数（平值认购从 0.0219 变 0.219）、PCR 用成交量（到期日失真）、
多标的各跑各的窗口（排名只是"谁恰好赶上涨势"）、一只挂掉整批 502。

纪律：改前写 `.teeth-bak`；开跑预检残留；try/finally；收尾全量复检通过才删备份。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
BAK = ".teeth-bak"

T = "backend/app/ticks.py"
TT = "backend/tests/test_ticks.py::"
O = "backend/app/options.py"
OT = "backend/tests/test_options.py::"
M = "backend/app/main.py"
MT = "backend/tests/test_backtest_multi.py::"

TEETH = [
    (
        "L1", "逐笔金额少乘 100（1 手当 1 股，净流入小两个数量级）",
        T,
        'r["amount"] = round(r["price"] * r["lots"] * 100, 2)',
        'r["amount"] = round(r["price"] * r["lots"], 2)',
        [TT + "test_amount_uses_100_shares_per_lot"],
    ),
    (
        "L2", "科创板也估金额（手数口径不可靠，却拿去和龙虎榜对账）",
        T,
        "    if not star:\n"
        "        for r in rows:",
        "    if True:\n"
        "        for r in rows:",
        [TT + "test_star_market_has_no_amount"],
    ),
    (
        "L3", "主动买卖方向按涨跌反推（价格没变的主动买被漏掉）",
        T,
        '    side = "buy" if d == "2" else "sell" if d == "1" else "neutral"',
        '    side = "buy" if price > 0 else "sell"',
        [TT + "test_maps_time_price_lots_and_side"],
    ),
    (
        "L4", "空逐笔当成空表（未开盘/停牌看起来像今天没成交）",
        T,
        '    if not rows:\n'
        "        # 空集有两种：未开盘 / 停牌 / 非交易时段。都不是故障，如实说。",
        "    if False:\n"
        "        # 空集有两种：未开盘 / 停牌 / 非交易时段。都不是故障，如实说。",
        [TT + "test_empty_is_an_error_not_an_empty_table"],
    ),
    (
        "L5", "期权价格除数用 1000（平值认购 0.0219 变 0.219，像贵 10 倍）",
        O,
        'round(_num(x.get("f2")) / 10000, 5)',
        'round(_num(x.get("f2")) / 1000, 5)',
        [OT + "test_price_strike_and_pct_have_different_scales"],
    ),
    (
        "L6", "认购认沽只取一个请求（PCR 变成 0 或 null）",
        O,
        '    puts = _side(code, "10")',
        '    puts = []',
        [OT + "test_calls_and_puts_come_from_two_requests"],
    ),
    (
        "L7", "期权链按行权价单键分组（不同到期月同价位互相覆盖）",
        O,
        '        by_strike.setdefault((p["month"] or "", p["strike"]),',
        '        by_strike.setdefault((None, p["strike"]),',
        [OT + "test_same_strike_in_two_months_does_not_overwrite"],
    ),
    (
        "L8", "PCR 用成交量（到期日合约异常放大，看跌头寸被误读）",
        O,
        '"pcr_oi": round(put_oi / call_oi, 4) if call_oi else None,',
        '"pcr_oi": round(put_vol / call_vol, 4) if call_vol else None,',
        [OT + "test_pcr_uses_open_interest"],
    ),
    (
        "L9", "编造隐含波动率（源方没给，自己反解一个看起来专业的数）",
        O,
        '            "源方未提供隐含波动率与希腊字母（相关列为空），本平台不自行反解",',
        '            "隐含波动率 25.00%，希腊字母已计算",',
        [OT + "test_no_implied_volatility_is_invented"],
    ),
    (
        "L10", "多标的各跑各的窗口（排名变成「谁恰好赶上涨势」）",
        M,
        "        window = [b for b in bars if common_start <= b.date <= common_end] if aligned else bars",
        "        window = bars",
        [MT + "test_common_window_is_intersection"],
    ),
    (
        "L11", "一只标的取不到就整批失败（另外 19 只白跑）",
        M,
        '        except (SourceError, HTTPException) as e:\n'
        '            errors.append({"symbol": sym, "error": f"取不到日K：{e}"})',
        '        except (SourceError, HTTPException) as e:\n'
        '            raise HTTPException(502, f"取不到日K：{e}") from None',
        [MT + "test_one_bad_symbol_does_not_kill_the_batch"],
    ),
    (
        "L12", "排序把收益恰好 0 当缺失（排到末尾）",
        M,
        "    rows.sort(key=_rank, reverse=True)\n"
        "\n"
        "    notes = []",
        "    rows.sort(key=_rank)\n"
        "\n"
        "    notes = []",
        [MT + "test_ranks_by_total_return_desc"],
    ),
    (
        "L13", "用户给一个参数就整包替换默认（ma_cross 缺 slow 直接崩）",
        M,
        "    base.update(req.params or {})",
        "    base = dict(req.params or {})",
        [MT + "test_same_params_and_cost_for_all"],
    ),
    (
        "L14", "改回 ZoneInfo('Asia/Shanghai')（Windows 无 IANA 时区库，CI 红+无 Windows 包）",
        O,
        "    now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8)))",
        "    from zoneinfo import ZoneInfo\n"
        "    now = _dt.datetime.now(ZoneInfo('Asia/Shanghai'))",
        [OT + "test_no_zoneinfo_dependency_for_windows"],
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
