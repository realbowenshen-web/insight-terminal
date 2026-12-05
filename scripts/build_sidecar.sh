#!/usr/bin/env bash
# 本地开发用：为当前架构打 sidecar，并补齐 tauri dev 需要的目标三元组文件名。
set -euo pipefail
cd "$(dirname "$0")/.."

ARCH="$(uname -m)"
[ "$ARCH" = "arm64" ] && TRIPLE="aarch64-apple-darwin" || TRIPLE="x86_64-apple-darwin"

.venv/bin/python -m PyInstaller --onefile --name insight-server-"$TRIPLE" \
  backend/run_server.py --distpath src-tauri/binaries --workpath build/pyp \
  --specpath build/pyp --noconfirm --add-data "$PWD/backend/migrations:migrations"
mkdir -p src-tauri/binaries
# tauri dev 会找当前 target 三元组；arm64 机器上再备一份 x86_64 名以防 rosetta 场景
if [ "$TRIPLE" = "aarch64-apple-darwin" ]; then
  cp src-tauri/binaries/insight-server-aarch64-apple-darwin \
     src-tauri/binaries/insight-server-x86_64-apple-darwin
fi
chmod +x src-tauri/binaries/insight-server-*
echo "sidecar ready: src-tauri/binaries/insight-server-$TRIPLE"
