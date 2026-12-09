"""验证「按此样式合成视频」的降分辨率提速路径。

4320×7680 这类视频超出 Pascal NVENC 的编码能力，原尺寸合成会回退 x264，
46 秒实测 12 分钟。烧录前先等比缩小即可走 GPU，且 ASS 视觉大小不变。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from subgen.audio import FFmpeg  # noqa: E402
from subgen.review import ReviewApi, prepare  # noqa: E402
from _fixtures import require_media  # noqa: E402


def main() -> int:
    print("=" * 62)
    print("合成分辨率上限 · 验证")
    print("=" * 62)
    V = require_media("测试视频")

    ff = FFmpeg()
    tmp = tempfile.mkdtemp(prefix="subgen_burn_size_")
    clip = os.path.join(tmp, "clip.mp4")
    # 只取 3 秒，测试要快
    subprocess.run(
        [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-t", "3", "-i", V, "-c:v", "libx264", "-preset", "ultrafast",
         "-an", clip], check=True,
    )
    w, h = ff.video_size(clip)
    srt = os.path.join(tmp, "clip.srt")
    with open(srt, "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,200 --> 00:00:02,500\nTEST 字幕\n\n")
    prepare(clip, srt)

    api = ReviewApi()
    out = os.path.join(tmp, "out.mp4")
    cap = 1280
    r = api.render_video(
        {"font": "Microsoft YaHei", "font_size": 30, "outline": 2,
         "outline_color": "#000000", "position": "bottom",
         "render_max_height": cap},
        [{"start": 0.2, "end": 2.5, "text": "TEST 字幕"}],
        out,
    )
    ok = bool(r.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  合成成功" + ("" if ok else f"  {r.get('error')}"))
    if not ok:
        return 1

    size = tuple(r.get("size") or (0, 0))
    exp_h = min(h, cap) if h > cap else h
    if exp_h % 2:
        exp_h -= 1
    exp_w = max(2, int(w * exp_h / float(h)) // 2 * 2) if h > cap else w
    good = size == (exp_w, exp_h)
    print(f"  {'PASS' if good else 'FAIL'}  输出尺寸受控：{size}，期望 {(exp_w, exp_h)}"
          f"（源 {w}×{h}）")
    good2 = os.path.isfile(out) and os.path.getsize(out) > 1024
    print(f"  {'PASS' if good2 else 'FAIL'}  输出文件有效")
    print(f"  编码器：{r.get('encoder')} / {r.get('codec')}")

    # HEVC 原尺寸：不降采样，交给 hevc_nvenc（上限 8192×8192）
    out2 = os.path.join(tmp, "out_hevc.mp4")
    r2 = api.render_video(
        {"font": "Microsoft YaHei", "font_size": 30, "outline": 2,
         "outline_color": "#000000", "position": "bottom",
         "render_max_height": 0, "render_codec": "hevc"},
        [{"start": 0.2, "end": 2.5, "text": "TEST 字幕"}],
        out2,
    )
    ok2 = bool(r2.get("ok"))
    if not ok2:
        print(f"  FAIL  HEVC 合成：{r2.get('error')}")
        return 1
    good3 = r2.get("codec") == "hevc" and tuple(r2.get("size") or ()) == (w, h)
    print(f"  {'PASS' if good3 else 'FAIL'}  HEVC 原尺寸：{r2.get('size')}"
          f" / {r2.get('encoder')} / {r2.get('codec')}")
    good4 = os.path.isfile(out2) and os.path.getsize(out2) > 1024
    print(f"  {'PASS' if good4 else 'FAIL'}  HEVC 输出文件有效")
    return 0 if (good and good2 and good3 and good4) else 1


if __name__ == "__main__":
    raise SystemExit(main())
