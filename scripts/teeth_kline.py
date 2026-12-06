#!/usr/bin/env python3
"""牙齿自检：本轮三处守卫的变异测试。

流程（照老板定的四件套）：
  1. 开跑前把原文备份到磁盘 `.teeth-bak`，并**预检残留**（上次被杀掉留下的变异）；
  2. 逐个把实现改回缺陷形态，跑指定用例，断言"报红且报的是预测那条"；
  3. `try/finally` 还原 + sha256 校验；
  4. 收尾全量复检 + 非零退出。

用法：backend/.venv/bin/python scripts/teeth_kline.py
退出码 0 = 三条牙都咬住了。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
PY = ROOT / ".venv" / "bin" / "python"

# (编号, 文件, 原串, 缺陷形态, 说明, 期望报红的用例)
MUTATIONS = [
    (
        "K1",
        BACKEND / "app" / "sources.py",
        '''    data = _get_json_any(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"''',
        '''    data = _get_json(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"''',
        "新浪日K改用「只认 dict」的旧读法 —— 顶层是数组时会被判报文结构不符，兜底永远走不到",
        "tests/test_kline_sources.py::test_sina_kline_accepts_array_payload",
    ),
    (
        "K2",
        BACKEND / "app" / "main.py",
        '''            "FROM kline_daily WHERE symbol=? AND market=? ORDER BY date",
            [code, market],''',
        '''            "FROM kline_daily WHERE symbol=? ORDER BY date",
            [code],''',
        "K线缓存读回只按 symbol —— 上证 000001 与平安银行 000001 混成一条序列",
        "tests/test_kline_sources.py::test_kline_cache_isolates_index_from_stock",
    ),
    (
        "K3",
        BACKEND / "app" / "sources.py",
        '''                     ("tencent", fetch_tencent),
                     ("sina", fetch_sina_kline)):''',
        '''                     ("tencent", fetch_tencent)):''',
        "回退链砍掉新浪 —— 东财与腾讯同时被拦时指数择时整块空白",
        "tests/test_kline_sources.py::test_fallback_reaches_sina_when_first_two_down",
    ),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def backup_path(p: Path) -> Path:
    return p.with_suffix(p.suffix + ".teeth-bak")


def restore(p: Path) -> None:
    b = backup_path(p)
    if b.exists():
        shutil.copy2(b, p)
        b.unlink()


def run_one(test_id: str) -> tuple[int, str]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", test_id, "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=BACKEND, capture_output=True, text=True,
        env={**__import__("os").environ,
             "HTTP_PROXY": "", "HTTPS_PROXY": "", "http_proxy": "", "https_proxy": "",
             "NO_PROXY": "127.0.0.1,localhost"},
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    # ---- 预检：上次被杀留下的变异必须自动还原 ----
    leftovers = [p for _, p, *_ in MUTATIONS if backup_path(p).exists()]
    for p in leftovers:
        print(f"[warn] 发现残留备份 {backup_path(p).name}，按备份还原")
        restore(p)

    hashes = {p: sha(p) for _, p, *_ in MUTATIONS}
    # 写完盘先留备份（进程被杀也不丢原文）
    for _, p, *_ in MUTATIONS:
        shutil.copy2(p, backup_path(p))

    ok = 0
    try:
        for mid, path, good, bad, why, test_id in MUTATIONS:
            src = path.read_text(encoding="utf-8")
            if good not in src:
                print(f"[ANCHOR-FAIL] {mid}: 锚点没命中，判据失效 —— 变异未执行")
                continue
            try:
                path.write_text(src.replace(good, bad, 1), encoding="utf-8")
                code, out = run_one(test_id)
            finally:
                restore(path)
                path.write_text(src, encoding="utf-8")
                if sha(path) != hashes[path]:
                    print(f"[FATAL] {mid}: 还原后 sha256 不一致，立即中止")
                    return 2
            if code == 0:
                print(f"[无牙] {mid}: {why}\n        用例 {test_id} 仍绿")
            else:
                last = [ln for ln in out.splitlines() if ln.startswith("FAILED")] or ["?"]
                print(f"[咬住] {mid}: {why}\n        → {last[0]}")
                ok += 1
        print(f"\n牙齿 {ok}/{len(MUTATIONS)}")
    finally:
        for p in hashes:
            restore(p)

    # ---- 收尾：全量复检，绿了才删备份 ----
    code, out = run_one("tests/")
    tail = out.strip().splitlines()[-1] if out.strip() else "?"
    if code != 0:
        print(f"[复检失败] 全量测试未绿：{tail}")
        return 1
    print(f"[复检通过] {tail}")
    for p in hashes:
        backup_path(p).unlink(missing_ok=True)
    return 0 if ok == len(MUTATIONS) else 1


if __name__ == "__main__":
    sys.exit(main())
