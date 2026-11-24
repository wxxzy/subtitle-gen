#!/usr/bin/env bash
# subgen 命令行入口（macOS / Linux）
# 用法：./scripts/subgen.sh 视频.mp4 -t en
set -euo pipefail

cd "$(dirname "$0")/.."
VPY="./.venv/bin/python"

if [ ! -x "$VPY" ]; then
  echo "[X] 未找到运行环境，请先执行：bash scripts/install-macos.sh"
  exit 1
fi

exec "$VPY" -m subgen.cli "$@"
