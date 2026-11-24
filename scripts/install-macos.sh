#!/usr/bin/env bash
# subgen 环境安装（macOS / Linux）
# 用法：bash scripts/install-macos.sh
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"

echo "============================================================"
echo "  subgen 环境安装  ($(uname -s))"
echo "============================================================"
echo

# ---------- 1. Python ----------
PY=""
for c in python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1; then
    ver=$("$c" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo "")
    case "$ver" in
      3.10|3.11|3.12) PY="$c"; break ;;
    esac
  fi
done

if [ -z "$PY" ]; then
  echo "[X] 未找到 Python 3.10 ~ 3.12"
  echo "    macOS 建议：brew install python@3.11"
  echo "    或从 python.org 下载安装包"
  exit 1
fi
echo "[OK] $($PY --version)  ($PY)"

# ---------- 2. ffmpeg ----------
if command -v ffmpeg >/dev/null 2>&1; then
  echo "[OK] ffmpeg $(ffmpeg -version 2>/dev/null | head -1 | awk '{print $3}')"
else
  echo "[!] 未找到 ffmpeg"
  if command -v brew >/dev/null 2>&1; then
    echo "    正在用 Homebrew 安装（约 1~2 分钟）..."
    brew install ffmpeg
  else
    echo "    请先安装 Homebrew（https://brew.sh），再执行："
    echo "      brew install ffmpeg"
    exit 1
  fi
fi

# ---------- 3. 虚拟环境 ----------
if [ ! -x ".venv/bin/python" ]; then
  echo "[..] 创建虚拟环境"
  "$PY" -m venv .venv
fi
VPY="$ROOT/.venv/bin/python"
if [ ! -x "$VPY" ]; then
  echo "[X] 虚拟环境创建失败"
  exit 1
fi
echo "[OK] 虚拟环境就绪"

# ---------- 4. 依赖 ----------
echo "[..] 安装依赖（约 300 MB，首次需要几分钟）"
# 国内网络慢的话可以保留镜像源；海外可删掉 -i 参数
MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"
if ! "$VPY" -m pip install --upgrade pip -i "$MIRROR" -q 2>/dev/null; then
  echo "    镜像源不可用，改用官方源"
  "$VPY" -m pip install --upgrade pip -q
  MIRROR=""
fi

if [ -n "$MIRROR" ]; then
  "$VPY" -m pip install -r requirements.txt -i "$MIRROR"
else
  "$VPY" -m pip install -r requirements.txt
fi

# ---------- 5. 自检 ----------
echo
echo "[OK] 安装完成，正在自检..."
echo
"$VPY" -m subgen.cli --check || true
echo
echo "------------------------------------------------------------"
echo " 用法："
echo "   ./scripts/subgen.sh 视频.mp4             # 命令行"
echo "   ./scripts/启动界面.command                # 图形界面"
echo "------------------------------------------------------------"
