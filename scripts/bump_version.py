#!/usr/bin/env python3
"""三处版本同步：package.json / src-tauri/tauri.conf.json / src-tauri/Cargo.toml。

判据：三处任一不一致即退出非零（release_health_gate 同款纪律，防止出包装成旧版本号）。
用法: python3 scripts/bump_version.py 0.1.2          # 写入
      python3 scripts/bump_version.py --check        # 只校验一致性
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "package.json"
CONF = ROOT / "src-tauri" / "tauri.conf.json"
CARGO = ROOT / "src-tauri" / "Cargo.toml"


def read_versions() -> dict[str, str]:
    pkg = json.loads(PKG.read_text(encoding="utf-8"))["version"]
    conf = json.loads(CONF.read_text(encoding="utf-8"))["version"]
    m = re.search(r'^version\s*=\s*"([^"]+)"', CARGO.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit("Cargo.toml 里找不到 version")
    return {"package.json": pkg, "tauri.conf.json": conf, "Cargo.toml": m.group(1)}


def write_version(v: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", v):
        raise SystemExit(f"版本号格式不对: {v}")
    d = json.loads(PKG.read_text(encoding="utf-8"))
    d["version"] = v
    PKG.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    c = json.loads(CONF.read_text(encoding="utf-8"))
    c["version"] = v
    CONF.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    s = CARGO.read_text(encoding="utf-8")
    s2, n = re.subn(r'^version\s*=\s*"[^"]+"', f'version = "{v}"', s, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("Cargo.toml 的 package.version 替换失败")
    CARGO.write_text(s2, encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--check":
        vs = read_versions()
        ok = len(set(vs.values())) == 1
        print(("OK: " if ok else "MISMATCH: ") + json.dumps(vs, ensure_ascii=False))
        return 0 if ok else 1
    v = sys.argv[1]
    write_version(v)
    vs = read_versions()
    ok = len(set(vs.values())) == 1
    print(("bumped to " if ok else "FAILED ") + json.dumps(vs, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
