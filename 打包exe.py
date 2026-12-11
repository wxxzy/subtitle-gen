"""一键打包 Windows 可执行版本。

    python 打包exe.py

产物：dist_exe/字幕生成/（文件夹版，可整个拷走或压成 zip）
  - 字幕生成.exe            双击进图形界面
  - 字幕生成-命令行.exe      命令行用法：字幕生成-命令行.exe 视频.mp4
  - webui/                  界面文件（独立存放，改了不用重新打包）
  - bin/ffmpeg.exe,ffprobe  随包自带，用户电脑不用装
  - models/                 模型缓存目录（首次运行自动下载到这）
  - _internal/              Python 运行库（含 CUDA，约 2GB）
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

APP = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(APP, "build_exe.spec")
# PyInstaller 的 COLLECT 直接写到 dist/<name>，spec 里的 DIST 常量仅作说明
BUNDLE = os.path.join(APP, "dist", "字幕生成")

FFMPEG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", ""),
    "Microsoft", "WinGet", "Packages",
    "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe",
    "ffmpeg-8.1.2-full_build", "bin",
)
PY = os.path.join(APP, ".venv", "Scripts", "python.exe")


def banner(msg: str):
    print("=" * 62)
    print(msg)
    print("=" * 62)


def main() -> int:
    if not os.path.isfile(PY):
        print("[X] 未找到 .venv，请先运行 install.bat")
        return 1

    banner("1/4  PyInstaller 构建（CUDA 依赖约 2GB，需要几分钟）")
    t0 = time.time()
    r = subprocess.run(
        [PY, "-m", "PyInstaller", "--noconfirm", "--clean", SPEC],
        cwd=APP,
    )
    if r.returncode != 0:
        print(f"[X] 构建失败（exit={r.returncode}）")
        return r.returncode
    print(f"[OK] 构建完成 {time.time() - t0:.0f}s")

    if not os.path.isdir(BUNDLE):
        print(f"[X] 未找到产物目录：{BUNDLE}")
        return 1

    banner("2/4  复制界面文件")
    dst_webui = os.path.join(BUNDLE, "webui")
    os.makedirs(dst_webui, exist_ok=True)
    for fn in ("index.html", "review.html"):
        src = os.path.join(APP, "webui", fn)
        if not os.path.isfile(src):
            print(f"[X] 缺少界面文件：{src}")
            return 1
        shutil.copy2(src, os.path.join(dst_webui, fn))
        print(f"  + webui/{fn}")

    banner("3/4  复制 ffmpeg / ffprobe")
    dst_bin = os.path.join(BUNDLE, "bin")
    os.makedirs(dst_bin, exist_ok=True)
    if not os.path.isdir(FFMPEG_DIR):
        print(f"[!] 未找到完整版 ffmpeg：{FFMPEG_DIR}")
        print("    将退回系统 PATH 里的 ffmpeg（用户机器也需自行安装）")
    else:
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            src = os.path.join(FFMPEG_DIR, name)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(dst_bin, name))
                print(f"  + bin/{name}  ({os.path.getsize(src)//1024//1024} MB)")

    os.makedirs(os.path.join(BUNDLE, "models"), exist_ok=True)
    print("  + models/（空目录，首次运行自动下载模型）")

    banner("4/4  写启动说明")
    readme = os.path.join(BUNDLE, "使用说明.txt")
    with open(readme, "w", encoding="utf-8") as f:
        f.write(
            "字幕生成 · Windows 版\n"
            "============================================================\n\n"
            "双击「字幕生成.exe」打开界面，把视频拖进去即可。\n\n"
            "命令行用法（可选）：\n"
            "  字幕生成-命令行.exe 视频.mp4\n"
            "  字幕生成-命令行.exe --check      环境自检\n"
            "  字幕生成-命令行.exe --list-models\n\n"
            "目录说明：\n"
            "  webui/    界面文件，改完直接重新双击即可生效（不用重打包）\n"
            "  bin/      自带 ffmpeg/ffprobe，不依赖系统安装\n"
            "  models/   模型缓存，首次运行自动下载（约几百 MB）\n"
            "  out/      运行日志与临时文件\n\n"
            "注意：模型首次下载需要联网；之后可离线使用。\n"
            "GPU 加速需要 NVIDIA 显卡 + 驱动；没有显卡会自动用 CPU（较慢）。\n"
        )
    print("  + 使用说明.txt")

    banner("完成")
    print(f"目录：{BUNDLE}")
    size = sum(
        os.path.getsize(os.path.join(dp, fn))
        for dp, _, fns in os.walk(BUNDLE) for fn in fns
    )
    print(f"体积：{size / 1024**3:.2f} GB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
