#!/usr/bin/env bash
# subgen 图形界面入口（macOS）
# 双击本文件即可启动；也可以在终端执行。
set -euo pipefail

cd "$(dirname "$0")/.."
VPY="./.venv/bin/python"

if [ ! -x "$VPY" ]; then
  echo "[X] 未找到运行环境，请先执行：bash scripts/install-macos.sh"
  echo
  read -n 1 -s -r -p "按任意键关闭..."
  exit 1
fi

# 界面起不来时把错误留在终端里，别一闪而过
if ! "$VPY" -m subgen.gui_main; then
  echo
  echo "[!] 界面启动失败。可尝试："
  echo "    1) 命令行方式：./scripts/subgen.sh 视频.mp4"
  echo "    2) 检查 pywebview：$VPY -c 'import webview; print(webview.__version__)'"
  echo
  read -n 1 -s -r -p "按任意键关闭..."
  exit 1
fi
