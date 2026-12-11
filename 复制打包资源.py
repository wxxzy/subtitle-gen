"""PyInstaller 重建后会清空 bundle 目录，用它把界面/ffmpeg/说明补回去。

用法：python 复制打包资源.py
"""

from __future__ import annotations

import os
import shutil

APP = os.path.dirname(os.path.abspath(__file__))
BUNDLE = os.path.join(APP, "dist", "字幕生成")
FFMPEG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", ""),
    "Microsoft", "WinGet", "Packages",
    "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe",
    "ffmpeg-8.1.2-full_build", "bin",
)


def main() -> int:
    if not os.path.isdir(BUNDLE):
        print(f"[X] 先运行 PyInstaller 构建，生成 {BUNDLE}")
        return 1

    webui = os.path.join(BUNDLE, "webui")
    os.makedirs(webui, exist_ok=True)
    for fn in ("index.html", "review.html"):
        shutil.copy2(os.path.join(APP, "webui", fn), os.path.join(webui, fn))
        print(f"  + webui/{fn}")

    bindir = os.path.join(BUNDLE, "bin")
    os.makedirs(bindir, exist_ok=True)
    if os.path.isdir(FFMPEG_DIR):
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            shutil.copy2(os.path.join(FFMPEG_DIR, name), os.path.join(bindir, name))
            print(f"  + bin/{name}")
    else:
        print("[!] 未找到完整版 ffmpeg，将沿用系统 PATH")

    os.makedirs(os.path.join(BUNDLE, "models"), exist_ok=True)
    with open(os.path.join(BUNDLE, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(
            "字幕生成 · Windows 版\n"
            "============================================================\n\n"
            "双击「字幕生成.exe」打开界面，把视频拖进去即可。\n\n"
            "命令行用法（可选）：\n"
            "  字幕生成-命令行.exe 视频.mp4\n"
            "  字幕生成-命令行.exe --check      环境自检\n"
            "  字幕生成-命令行.exe --list-models\n\n"
            "目录说明：\n"
            "  webui/    界面文件，可独立替换，不用重新打包\n"
            "  bin/      自带 ffmpeg/ffprobe，不依赖系统安装\n"
            "  models/   模型缓存，首次运行自动下载\n"
            "  out/      运行日志与临时文件\n\n"
            "首次下载模型需要联网；之后可离线使用。\n"
            "GPU 加速需要 NVIDIA 显卡与驱动；没有则自动用 CPU。\n"
        )
    print("  + 使用说明.txt")
    print(f"[OK] 资源已就位：{BUNDLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
