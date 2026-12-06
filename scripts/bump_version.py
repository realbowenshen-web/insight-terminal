#!/usr/bin/env python3
"""版本同步（四处）：package.json / src-tauri/tauri.conf.json / src-tauri/Cargo.toml
/ backend/app/main.py 的 VERSION 常量。

为什么含 main.py：sidecar 的 /health 报的是 main.py 的 VERSION。曾经只同步前三处，
结果装的是 0.1.2 而 /health 报 0.1.0 —— 排查时会被误判成「装的是旧版」（血证）。

判据：四处任一不一致即退出非零，防止出包装成旧版本号。
用法: python3 scripts/bump_version.py 0.1.3          # 写入四处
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
MAIN = ROOT / "backend" / "app" / "main.py"

VERSION_RE = r'^VERSION\s*=\s*"([^"]+)"'


def read_versions() -> dict[str, str]:
    pkg = json.loads(PKG.read_text(encoding="utf-8"))["version"]
    conf = json.loads(CONF.read_text(encoding="utf-8"))["version"]
    m = re.search(r'^version\s*=\s*"([^"]+)"', CARGO.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit("Cargo.toml 里找不到 version")
    m2 = re.search(VERSION_RE, MAIN.read_text(encoding="utf-8"), re.M)
    if not m2:
        raise SystemExit('backend/app/main.py 里找不到 VERSION = "x.y.z"')
    return {
        "package.json": pkg,
        "tauri.conf.json": conf,
        "Cargo.toml": m.group(1),
        "main.py": m2.group(1),
    }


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

    m = MAIN.read_text(encoding="utf-8")
    m2, n2 = re.subn(VERSION_RE, f'VERSION = "{v}"', m, count=1, flags=re.M)
    if n2 != 1:
        raise SystemExit("main.py 的 VERSION 替换失败")
    MAIN.write_text(m2, encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--check":
        vs = read_versions()
        ok = len(set(vs.values())) == 1
        print(("OK: " if ok else "MISMATCH: ") + json.dumps(vs, ensure_ascii=False))
        return 0 if ok else 1
    write_version(sys.argv[1])
    vs = read_versions()
    ok = len(set(vs.values())) == 1
    print(("bumped to " if ok else "FAILED ") + json.dumps(vs, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
