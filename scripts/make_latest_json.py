"""生成 updater 的 latest.json：从 Release 下载的 .sig 文件拼装三平台条目。

用法: make_latest_json.py <tag> <sigs_dir> <out_file>
平台 -> 产物映射（洞见终端的 bundle 形态）:
  darwin-aarch64  InsightTerminal_<v>_aarch64.app.tar.gz   (.app.tar.gz.sig)
  darwin-x86_64   InsightTerminal_<v>_x64.app.tar.gz       (.app.tar.gz.sig)
  windows-x86_64  InsightTerminal_<v>_x64-setup.exe        (nsis .exe.sig)
缺哪块平台就如实缺，不造假条目。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = "realbowenshen-web/insight-terminal"


def find_sig(sigs: Path, pattern: str) -> Path | None:
    hits = sorted(sigs.glob(pattern))
    return hits[0] if hits else None


def main() -> None:
    tag, sigs_dir, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    version = tag.lstrip("v")
    base = f"https://github.com/{REPO}/releases/download/{tag}"
    mapping = {
        "darwin-aarch64": (
            f"InsightTerminal_{version}_aarch64.app.tar.gz",
            f"InsightTerminal_{version}_aarch64.app.tar.gz.sig",
        ),
        "darwin-x86_64": (
            f"InsightTerminal_{version}_x64.app.tar.gz",
            f"InsightTerminal_{version}_x64.app.tar.gz.sig",
        ),
        "windows-x86_64": (
            f"InsightTerminal_{version}_x64-setup.exe",
            f"InsightTerminal_{version}_x64-setup.exe.sig",
        ),
    }
    platforms = {}
    missing = []
    for plat, (artifact, sig_name) in mapping.items():
        sig = find_sig(sigs, sig_name)
        if sig is None:
            missing.append(plat)
            continue
        platforms[plat] = {
            "signature": sig.read_text(encoding="utf-8").strip(),
            "url": f"{base}/{artifact}",
        }
    if not platforms:
        raise SystemExit(f"no signature for any platform; sigs dir has: {[p.name for p in sigs_dir.glob('*')]}")
    data = {"version": version, "notes": f"洞见终端 {tag}", "platforms": platforms}
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"latest.json written: platforms={sorted(platforms)} missing={missing or 'none'}")


if __name__ == "__main__":
    main()
