"""收集 Tauri bundle 产出的 .sig 并上传到当前 Release。

不用 shell glob：Windows runner 的 Git Bash 下 glob/find 都不可靠（实测返回空）。
os.walk 显式遍历，并打印诊断（cwd、目标目录是否存在、命中数）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path("src-tauri") / "target"


def find_sigs() -> list[Path]:
    if not ROOT.exists():
        print(f"[diag] {ROOT} 不存在，cwd={os.getcwd()}")
        return []
    hits: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(ROOT):
        if "bundle" not in dirpath.split(os.sep):
            continue
        for fn in filenames:
            if fn.endswith(".sig"):
                hits.append(Path(dirpath) / fn)
    return sorted(hits)


def main() -> int:
    tag = sys.argv[1] if len(sys.argv) > 1 else ""
    sigs = find_sigs()
    print(f"[diag] cwd={os.getcwd()}")
    print(f"[diag] 命中 {len(sigs)} 个 .sig")
    for s in sigs:
        print(f"  {s}")
    if not sigs:
        print("无签名文件，跳过上传（不视为失败）")
        return 0
    if not tag:
        print("未给 tag，只列举不上传")
        return 0
    cmd = ["gh", "release", "upload", tag, "--clobber", *[str(s) for s in sigs]]
    print("[run]", " ".join(cmd))
    r = subprocess.run(cmd)
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
