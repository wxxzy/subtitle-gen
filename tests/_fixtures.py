"""测试素材定位（多个测试脚本共用）。

为什么单独抽出来：早期每个测试都硬编码了一个本机路径
（形如 C:/workspaces/xhs-video-downloader/...），
换台机器或那个目录被清理后，测试就会失败，看起来像代码坏了。

现在按优先级找：
  1. 环境变量 SUBGEN_TEST_VIDEO（显式指定，最优先）
  2. 项目内 samples/ 目录
  3. 几个常见的历史路径

都找不到时返回 None，由调用方打印 SKIP 并退出 0 ——
缺素材不等于代码有问题，不该报 FAIL。
"""

from __future__ import annotations

import glob
import os

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_CANDIDATE_DIRS = [
    os.path.join(APP, "samples"),
    # 历史遗留的本机素材目录。用正斜杠：Windows 也认，且不用纠结转义
    "C:/workspaces/xhs-video-downloader/downloads/67a4612d000000000d009085",
]

_EXTS = ("*.mp4", "*.mkv", "*.mov", "*.wav", "*.m4a", "*.mp3")


def find_media(prefer_video: bool = True):
    """返回一个可用的测试素材路径，找不到返回 None。"""
    env = os.environ.get("SUBGEN_TEST_VIDEO", "").strip()
    if env and os.path.isfile(env):
        return env

    for d in _CANDIDATE_DIRS:
        if not os.path.isdir(d):
            continue
        found = []
        for pat in _EXTS:
            found.extend(glob.glob(os.path.join(d, pat)))
        if not found:
            continue
        found.sort()
        if prefer_video:
            vids = [f for f in found if f.lower().endswith((".mp4", ".mkv", ".mov"))]
            if vids:
                return vids[0]
        return found[0]
    return None


def require_media(name: str = "测试素材"):
    """取素材；拿不到就打印 SKIP 并退出（返回码 0，不算失败）。"""
    p = find_media()
    if p:
        print(f"  使用素材: {os.path.basename(p)}")
        return p

    print()
    print("=" * 64)
    print(f"SKIP  {name}不可用，跳过本测试")
    print("=" * 64)
    print("  这不是失败 —— 本测试需要一个真实的音视频文件才能验证。")
    print()
    print("  提供方式（任选其一）：")
    print("    1) 放一个文件到 samples/ 目录")
    print("    2) 设置环境变量：")
    print("         macOS/Linux : export SUBGEN_TEST_VIDEO=/path/to/video.mp4")
    print("         Windows     : set SUBGEN_TEST_VIDEO=C:/path/to/video.mp4")
    raise SystemExit(0)
