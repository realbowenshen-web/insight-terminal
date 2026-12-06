"""Collect Tauri bundle .sig files and upload them to the current GitHub Release.

Why not shell glob/find: on the Windows runner (Git Bash) both returned nothing
even though the files existed. os.walk is deterministic across platforms.

Why ASCII-only logs: Windows console is cp1252 by default; printing CJK raises
UnicodeEncodeError and fails the step. stdout is also reconfigured to UTF-8.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path("src-tauri") / "target"


def find_sigs() -> list[Path]:
    if not ROOT.exists():
        print(f"[diag] {ROOT} missing; cwd={os.getcwd()}")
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
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    tag = sys.argv[1] if len(sys.argv) > 1 else ""
    sigs = find_sigs()
    print(f"[diag] cwd={os.getcwd()}")
    print(f"[diag] sig count = {len(sigs)}")
    for s in sigs:
        print(f"  {s}")
    if not sigs:
        print("[diag] no .sig found; skip upload (not a failure)")
        return 0
    if not tag:
        print("[diag] no tag given; list only")
        return 0
    cmd = ["gh", "release", "upload", tag, "--clobber", *[str(s) for s in sigs]]
    print("[run] gh release upload", tag, "--clobber", f"{len(sigs)} files")
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    raise SystemExit(main())
