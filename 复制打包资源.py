"""PyInstaller 重建后会清空 bundle 目录，用它把界面/ffmpeg/模型/说明补回去。

用法：python 复制打包资源.py

模型缓存也会一起带上：用户机器断网时无需下载就能直接跑。
只复制"已下载完整"的模型目录（含 model.bin），缺的不管。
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

    # faster_whisper 的 VAD 模型：spec 里已声明，但若 COLLECT 被安全策略拦下
    # 没重建干净，这里兜底补一份；缺它会报 ONNX NO_SUCHFILE。
    vad_src = os.path.join(
        APP, ".venv", "Lib", "site-packages", "faster_whisper",
        "assets", "silero_vad_v6.onnx")
    vad_dst_dir = os.path.join(BUNDLE, "_internal", "faster_whisper", "assets")
    if os.path.isfile(vad_src):
        os.makedirs(vad_dst_dir, exist_ok=True)
        shutil.copy2(vad_src, os.path.join(vad_dst_dir, "silero_vad_v6.onnx"))
        print("  + _internal/faster_whisper/assets/silero_vad_v6.onnx")

    bindir = os.path.join(BUNDLE, "bin")
    os.makedirs(bindir, exist_ok=True)
    if os.path.isdir(FFMPEG_DIR):
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            shutil.copy2(os.path.join(FFMPEG_DIR, name), os.path.join(bindir, name))
            print(f"  + bin/{name}")
    else:
        print("[!] 未找到完整版 ffmpeg，将沿用系统 PATH")

    # 模型缓存：把源码目录里已下载完整的模型拷进包，做到开箱即用/断网可用
    src_models = os.path.join(APP, "models")
    dst_models = os.path.join(BUNDLE, "models")
    os.makedirs(dst_models, exist_ok=True)
    if os.path.isdir(src_models):
        for name in os.listdir(src_models):
            src_d = os.path.join(src_models, name)
            if not os.path.isdir(src_d):
                continue
            binf = os.path.join(src_d, "model.bin")
            if not (os.path.isfile(binf) and os.path.getsize(binf) > 10 * 1024 * 1024):
                continue  # 没下完整的不带，免得包里塞半成品
            dst_d = os.path.join(dst_models, name)
            if os.path.isdir(dst_d):
                continue
            print(f"  + models/{name}  ({os.path.getsize(binf)//1024//1024} MB)")
            shutil.copytree(src_d, dst_d)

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
            "  models/   已内置常用模型，断网也能直接生成字幕\n"
            "  out/      运行日志与临时文件\n\n"
            "内置 large-v3 模型，开箱即用；换其它模型时才需要联网下载。\n"
            "GPU 加速需要 NVIDIA 显卡与驱动；没有则自动用 CPU。\n"
        )
    print("  + 使用说明.txt")
    print(f"[OK] 资源已就位：{BUNDLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
