"""音视频处理：ffmpeg/ffprobe 封装。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional, Tuple

AUDIO_EXTS = {
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".amr",
}
VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp", ".rmvb",
}


class FFmpegNotFound(RuntimeError):
    pass


def progress_seconds(key: str, value: str) -> Optional[float]:
    """解析 `-progress` 输出的时间字段（秒）。

    历史坑：ffmpeg 的 out_time_us 与 out_time_ms **单位都是微秒**
    （out_time_ms 是早期命名错误），统一除以 1e6，别按毫秒算。
    """
    if key not in ("out_time_us", "out_time_ms"):
        return None
    try:
        return max(0.0, float(value) / 1e6)
    except (TypeError, ValueError):
        return None


def progress_percent(seconds: float, duration: float) -> Optional[float]:
    """按已编码秒数/总时长算百分比；总时长未知时返回 None（前端退化为已用时）。"""
    if not duration or duration <= 0:
        return None
    return max(0.0, min(100.0, seconds / duration * 100.0))


# 字幕轨的 language 元数据要 ISO 639-2/B 三字母码，播放器才认。
# 只写 zh 这类两字母码的话，MKV 里会出现 "und"（未定义）轨道，菜单里显示不出语言名。
ISO3 = {
    "zh": "chi", "en": "eng", "ja": "jpn", "ko": "kor", "fr": "fre",
    "de": "ger", "es": "spa", "ru": "rus", "pt": "por", "it": "ita",
    "ar": "ara", "th": "tha", "vi": "vie", "id": "ind", "hi": "hin",
    "nl": "dut", "pl": "pol", "tr": "tur", "sv": "swe", "da": "dan",
    "fi": "fin", "cs": "cze", "uk": "ukr", "he": "heb", "ms": "may",
    "yue": "chi", "und": "und",
}

# 轨道显示名（播放器字幕菜单里看到的名字）
TRACK_TITLES = {
    "zh": "中文", "en": "English", "ja": "日本語", "ko": "한국어",
    "fr": "Français", "de": "Deutsch", "es": "Español", "ru": "Русский",
    "pt": "Português", "it": "Italiano", "ar": "العربية", "th": "ไทย",
    "vi": "Tiếng Việt", "id": "Indonesia",
}


def _iso3(code: str) -> str:
    if not code:
        return "und"
    return ISO3.get(code.strip().lower(), code.strip().lower()[:3] or "und")


def _track_title(code: str) -> str:
    return TRACK_TITLES.get((code or "").strip().lower(), "")


def _which(name: str) -> Optional[str]:
    """查找可执行文件。优先 PATH，其次各平台常见安装位置。

    PATH 里找不到时才走兜底 —— 常见于：
      - Windows 用 scoop/winget 装了但没重开终端
      - macOS 用 Homebrew 装了但 shell 是旧会话
    """
    # 打包版把 ffmpeg 放在 exe 同级的 bin/ 里，优先用它 —— 用户机器不必装 ffmpeg。
    # 源码运行也兼容：项目根目录若放了 bin/ffmpeg.exe 同样生效。
    try:
        from .paths import bin_dir as _bin_dir
        bundled = os.path.join(_bin_dir(), name + (".exe" if sys.platform == "win32" else ""))
        if os.path.isfile(bundled):
            return bundled
    except Exception:
        pass

    p = shutil.which(name)
    if p:
        return p

    if sys.platform == "win32":
        cands = (
            rf"C:\ffmpeg\bin\{name}.exe",
            rf"C:\Program Files\ffmpeg\bin\{name}.exe",
            rf"C:\dev\ffmpeg\bin\{name}.exe",
            rf"C:\Users\{os.environ.get('USERNAME', '')}\scoop\shims\{name}.exe",
            rf"C:\ProgramData\chocolatey\bin\{name}.exe",
        )
    else:
        # macOS（Homebrew 在 Apple Silicon 是 /opt/homebrew，Intel 是 /usr/local）
        # 以及 Linux 的常见位置，一起覆盖
        cands = (
            f"/opt/homebrew/bin/{name}",
            f"/usr/local/bin/{name}",
            f"/opt/local/bin/{name}",
            f"/usr/bin/{name}",
        )

    for c in cands:
        if os.path.isfile(c):
            return c
    return None


# NVENC 硬件编码的单边分辨率上限（实测 + NVIDIA NVENC 能力表）：
# H.264 全系 GPU（Kepler→Blackwell）都是 4096×4096，换显卡也一样；
# HEVC 可到 8192×8192。超过上限报 "No capable devices found"。
H264_NVENC_MAX = 4096
HEVC_NVENC_MAX = 8192

# NVENC 可用性按 ffmpeg 路径缓存（探测一次要编码 3 帧小图，别反复做）。
# 只在本进程内有效：GPU/驱动状态变了重开程序即可重新探测。
_NVENC_CACHE: dict = {}
# NVDEC 硬件解码器（hevc_cuvid / h264_cuvid）可用性缓存，同上。
_CUVID_CACHE: dict = {}


def fit_size(width: int, height: int, max_height: int = 0) -> Tuple[int, int]:
    """烧录前按 max_height 等比缩放，返回偶数宽高（max_height=0 原样返回）。

    抽出来给 burn 和 plan_encoder / encoder_info 共用，
    保证界面预判的输出尺寸与实际编码尺寸一致。
    """
    if max_height and max_height > 0 and height > max_height:
        th = max(2, int(max_height) // 2 * 2)
        tw = max(2, int(round(width * th / float(height))) // 2 * 2)
        return tw, th
    return width, height


def srt_force_style(font: str, width: int, height: int) -> str:
    """给没有样式表的 SRT 生成 force_style，字号按画面分辨率换算。

    ffmpeg 的 subtitles 滤镜给 SRT 套的默认 ASS 画布是 384×288，libass
    再按「画面高度 / 288」放大。旧代码写死 FontSize=20，在 720×1280 竖屏
    上被放大到 20 × 1280/288 ≈ 89（实测字形高 54px，一行英文几乎撑满
    720 宽的屏幕），字大得离谱。

    这里用与生成 ASS 相同的 auto_fontsize()（屏高 4.5%，竖屏还受宽度
    限制），再折算回 384×288 画布单位：渲染出来的像素大小和 to_ass()
    生成的 ASS 一致，和校对页预览也是同一套观感。
    """
    from .formats import auto_fontsize, auto_margin_v
    w = max(1, int(width or 0))
    h = max(1, int(height or 0) if height else 1080)
    px = auto_fontsize(w, h)
    k = 288.0 / float(h)            # 实际像素 -> 384×288 画布单位
    fs = max(1, int(round(px * k)))
    # 描边/阴影/底边距同样按画布折算：换算后等价于 1080p 下的 2px / 1px，
    # 底边距与自动 ASS 一样占画面高度 12%（避开播放器进度条遮挡）
    outline = max(0.5, round(2.0 * 288.0 / 1080.0, 2))
    shadow = max(0.2, round(1.0 * 288.0 / 1080.0, 2))
    margin_v = max(1, int(round(auto_margin_v(h) * k)))
    parts = []
    if font:
        parts.append(f"FontName={font}")
    parts += [f"FontSize={fs}", f"Outline={outline}", f"Shadow={shadow}",
              f"MarginV={margin_v}", "Alignment=2"]
    return ",".join(parts)


def _nvenc_available(ffmpeg: str, codec: str = "h264_nvenc") -> bool:
    """机器上有没有可用的指定 NVENC 编码器（h264_nvenc / hevc_nvenc）。

    必须按编码器分别探测：H.264 NVENC 单边上限 4096（实测 4098×2304 就报
    No capable devices found），HEVC NVENC 能编到 8192。只探测一种会把
    另一种的能力误判掉。注意这里只说明「编码器能用」，实际分辨率是否超限
    要由 burn / plan_encoder 按 H264_NVENC_MAX / HEVC_NVENC_MAX 判断。

    烧录字幕优先用 NVENC 的原因：x264/libx265 CPU 编码按逻辑核数开帧线程，
    高分/长片成倍增长，容易把系统内存瞬间顶满；NVENC 实测更快且省内存。
    """
    key = (ffmpeg, codec)
    if key in _NVENC_CACHE:
        return _NVENC_CACHE[key]
    ok = False
    try:
        fd, probe_out = tempfile.mkstemp(suffix=".mp4", prefix="subgen_nvenc_")
        os.close(fd)
        try:
            r = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "nullsrc=s=256x256:r=30",
                 "-frames:v", "3", "-pix_fmt", "yuv420p",
                 "-c:v", codec, "-preset", "p4", probe_out],
                capture_output=True, timeout=60,
            )
            ok = r.returncode == 0 and os.path.getsize(probe_out) > 0
        finally:
            try:
                os.remove(probe_out)
            except OSError:
                pass
    except Exception:
        ok = False
    _NVENC_CACHE[key] = ok
    return ok


def _hwdec_available(ffmpeg: str, decoder: str = "hevc_cuvid") -> bool:
    """NVDEC 硬件解码器（hevc_cuvid / h264_cuvid）是否可用，按 ffmpeg 路径缓存。

    8K HEVC 用 CPU 软解只有 ~18fps，是整条 GPU 烧录链路的瓶颈；换 NVDEC
    硬解后（实测 4320×7680 源）1080×1920 烧录从 0.47x 提到 1.17x。
    探测方式：用 lavfi 生成 5 帧 256×256 码流，再用目标解码器解回来。
    """
    key = (ffmpeg, decoder)
    if key in _CUVID_CACHE:
        return _CUVID_CACHE[key]
    ok = False
    d = tempfile.mkdtemp(prefix="subgen_cuvid_")
    try:
        if decoder == "hevc_cuvid":
            encs, ext = ("hevc_nvenc", "libx265"), ".hevc"
        elif decoder == "h264_cuvid":
            encs, ext = ("h264_nvenc", "libx264"), ".h264"
        else:
            encs, ext = (), ""
        src = os.path.join(d, "probe" + ext)
        made = False
        for enc in encs:
            try:
                r = subprocess.run(
                    [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                     "-f", "lavfi", "-i", "nullsrc=s=256x256:r=30",
                     "-frames:v", "5", "-pix_fmt", "yuv420p",
                     "-c:v", enc, src],
                    capture_output=True, timeout=60,
                )
            except Exception:
                continue
            if r.returncode == 0 and os.path.isfile(src) and os.path.getsize(src) > 0:
                made = True
                break
        if made:
            try:
                r = subprocess.run(
                    [ffmpeg, "-hide_banner", "-loglevel", "error",
                     "-c:v", decoder, "-i", src, "-frames:v", "5",
                     "-f", "null", "-"],
                    capture_output=True, timeout=60,
                )
                ok = r.returncode == 0
            except Exception:
                ok = False
    except Exception:
        ok = False
    finally:
        try:
            for fn in os.listdir(d):
                os.remove(os.path.join(d, fn))
            os.rmdir(d)
        except OSError:
            pass
    _CUVID_CACHE[key] = ok
    return ok


def encoder_label(tag: str) -> str:
    """把编码器标记翻成用户看得懂的文字：GPU 硬件编码快，CPU 软件编码慢。"""
    t = (tag or "").lower()
    if t == "nvenc":
        return "GPU 硬件编码（NVENC）"
    if t in ("x264", "x265"):
        return f"CPU 软件编码（{t}，较慢）"
    return ""


class FFmpeg:
    def __init__(self) -> None:
        self.ffmpeg = _which("ffmpeg")
        self.ffprobe = _which("ffprobe")
        if not self.ffmpeg:
            raise FFmpegNotFound(
                "未找到 ffmpeg。请安装后重试：\n"
                "  winget install Gyan.FFmpeg\n"
                "  或到 https://www.gyan.dev/ffmpeg/builds/ 下载后把 bin 目录加入 PATH"
            )
        # 最近一次 burn 实际使用的编码器（"nvenc" / "x264" / "x265"），界面可展示
        self.last_encoder = ""
        # 最近一次 burn 的编码格式（"h264" / "hevc"）
        self.last_codec = "h264"
        # 最近一次 burn 的输出尺寸（烧录前可能等比降分辨率）
        self.out_size = (0, 0)

    def plan_encoder(self, codec: str = "h264", encoder: str = "auto",
                     width: int = 0, height: int = 0) -> dict:
        """合成前预判会走 GPU（NVENC）还是 CPU（x264/x265），供界面/日志提前提示。

        width/height: 烧录后的输出尺寸（已按 max_height 缩放过）；0=未知，不做分辨率判断。
        NVENC 探测结果按 ffmpeg 路径缓存，重复调用几乎零开销。

        返回 {"encoder": "nvenc"|"x264"|"x265", "gpu": bool, "codec": codec,
              "reason": ""|"nvenc_max_resolution", "limit": int, "width": int, "height": int}
        输出尺寸超过硬件单边上限（H.264 4096 / HEVC 8192）时 auto 只能走 CPU，
        reason 带出原因给界面提示「降分辨率或改 HEVC」。
        """
        codec = (codec or "h264").lower()
        if codec not in ("h264", "hevc"):
            codec = "h264"
        nv_name = "h264_nvenc" if codec == "h264" else "hevc_nvenc"
        cpu_tag = "x264" if codec == "h264" else "x265"
        limit = H264_NVENC_MAX if codec == "h264" else HEVC_NVENC_MAX
        w, h = int(width or 0), int(height or 0)
        over = max(w, h) > limit
        out = {"codec": codec, "reason": "", "limit": limit, "width": w, "height": h}
        if encoder in ("auto", "nvenc") and _nvenc_available(self.ffmpeg, nv_name):
            if over and encoder == "auto":
                return {**out, "encoder": cpu_tag, "gpu": False,
                        "reason": "nvenc_max_resolution"}
            return {**out, "encoder": "nvenc", "gpu": True,
                    "reason": "nvenc_max_resolution" if over else ""}
        return {**out, "encoder": cpu_tag, "gpu": False}

    # ------------------------------------------------------------ probe

    def probe(self, path: str) -> dict:
        """返回媒体信息。ffprobe 不在时用 ffmpeg -i 解析兜底。"""
        if self.ffprobe:
            cmd = [
                self.ffprobe, "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", path,
            ]
            try:
                out = subprocess.run(
                    cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
                )
                if out.returncode == 0 and out.stdout.strip():
                    return json.loads(out.stdout)
            except Exception:
                pass
        return self._probe_fallback(path)

    def _probe_fallback(self, path: str) -> dict:
        out = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-i", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        info: dict = {"format": {}, "streams": []}
        for line in (out.stderr or "").splitlines():
            line = line.strip()
            if line.startswith("Duration:"):
                hms = line.split("Duration:")[1].split(",")[0].strip()
                try:
                    h, m, s = hms.split(":")
                    info["format"]["duration"] = str(int(h) * 3600 + int(m) * 60 + float(s))
                except Exception:
                    pass
        return info

    def duration(self, path: str) -> float:
        info = self.probe(path)
        d = info.get("format", {}).get("duration")
        if d:
            try:
                return float(d)
            except Exception:
                pass
        for s in info.get("streams", []):
            if s.get("duration"):
                try:
                    return float(s["duration"])
                except Exception:
                    pass
        return 0.0

    def has_audio(self, path: str) -> bool:
        info = self.probe(path)
        return any(s.get("codec_type") == "audio" for s in info.get("streams", []))

    def video_size(self, path: str) -> Tuple[int, int]:
        """返回 (width, height)，判断不出时给 1920x1080。"""
        info = self.probe(path)
        for s in info.get("streams", []):
            if s.get("codec_type") == "video":
                w, h = s.get("width"), s.get("height")
                if w and h:
                    # 竖屏视频也按实际方向处理
                    return int(w), int(h)
        return 1920, 1080

    def video_codec(self, path: str) -> str:
        """返回首个视频流的编码名（hevc / h264 / ...），取不到时给空串。"""
        try:
            info = self.probe(path)
            for s in info.get("streams", []):
                if s.get("codec_type") == "video":
                    return str(s.get("codec_name") or "").lower()
        except Exception:
            pass
        return ""

    # ------------------------------------------------------------ extract

    def extract_audio(
        self,
        src: str,
        dst: str | None = None,
        *,
        sample_rate: int = 16000,
        mono: bool = True,
        denoise: bool = False,
        start: float | None = None,
        duration: float | None = None,
    ) -> str:
        """抽音轨为 16 kHz 单声道 wav —— Whisper 的原生输入规格。"""
        if dst is None:
            fd, dst = tempfile.mkstemp(suffix=".wav", prefix="subgen_")
            os.close(fd)

        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if start is not None:
            cmd += ["-ss", str(start)]
        cmd += ["-i", src]
        if duration is not None:
            cmd += ["-t", str(duration)]
        cmd += ["-vn", "-map", "0:a:0?", "-ac", "1" if mono else "2",
                "-ar", str(sample_rate), "-acodec", "pcm_s16le"]
        if denoise:
            # 轻度降噪 + 动态压缩，对带底噪的录屏/实地录音有改善
            cmd += ["-af", "afftdn=nf=-25,dynaudnorm=f=200:g=5"]
        cmd += [dst]

        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            raise RuntimeError(f"抽取音轨失败：{(r.stderr or '')[-600:]}")
        return dst

    # ------------------------------------------------------------ burn-in

    def burn(self, video: str, subtitle: str, out: str, *,
             font: str | None = None, force_style: str = "",
             encoder: str = "auto", max_height: int = 0,
             codec: str = "h264",
             progress_cb: Optional[Callable[[dict], None]] = None) -> str:
        """把字幕烧进画面（硬字幕）。

        max_height: 烧录前把画面等比缩到不超过该高度（0=原尺寸）。
            4320×7680 这类超高分辨率会超出 H.264 NVENC 的单边 4096 上限
            （NVIDIA 全系 GPU 的硬件限制，换卡也一样），NVENC 报
            "No capable devices found"，只能回退 x264 全片软编（60 秒 8K
            实测 ~30 分钟）。先缩到 ≤4096（如 1080×1920 / 2160×3840）再烧，
            NVENC 可用，且 ASS 按 PlayRes 等比缩放，字幕的视觉大小不变。

        ASS/SSA 自带样式表，直接用它的样式烧录（不做 force_style 覆盖），
        这样预览里调的字体/颜色/位置就是最终视频里的效果。
        普通 SRT 没有样式信息，由 srt_force_style() 按目标分辨率换算字号/
        描边/底边距（别让 libass 默认 384×288 画布把字放大到撑满屏）。

        codec: "h264"（默认）或 "hevc"。
            H.264 NVENC 单边上限 4096（全系 NVIDIA GPU 一样），超出时
            auto 模式直接走 CPU（不再先跑一次注定失败的 NVENC）；
            HEVC NVENC 上限 8192，可原尺寸硬编，但播放器兼容性略差。
            CPU 回退分别是 libx264 / libx265。

        encoder:
          "auto"  优先 NVENC（GPU 编码，快且省内存），失败自动回退 CPU
          "nvenc" 强制 NVENC，失败（含分辨率超限）报错
          "x264"  强制 CPU 编码（保留旧参数名，hevc 时实际用 libx265）

        GPU 尝试会先试 NVDEC 硬件解码（源是 HEVC/H.264 且解码器可用时）：
        8K 源 CPU 软解只有 ~18fps，是 GPU 链路的瓶颈；硬解失败自动换回软解再试。

        为什么默认 auto：x264 按逻辑核数开帧线程 + medium 的 lookahead，
        1080p60s 实测峰值内存 ~1GB，高分/长片成倍增长——在开着浏览器和 IDE
        的机器上点一次合成，系统内存就被顶到 100%。NVENC 实测 455MB、
        快 3 倍；回退时的 x264 也限制线程数（≤8）压住内存。
        """
        # 超高分辨率先降采样，再烧字幕：
        # 顺序必须是 scale -> subtitles。libass 读 ASS 的 PlayRes（原始分辨率），
        # 会把字号/边距按 PlayRes->实际帧大小等比缩放，所以视觉大小不变；
        # 若反过来 subtitles -> scale，先按原始分辨率渲染再缩，文字会被压小。
        w, h = self.video_size(video)
        tw, th = fit_size(w, h, max_height)

        p = os.path.abspath(subtitle).replace("\\", "/").replace(":", r"\:")
        if force_style:
            vf = f"subtitles='{p}':force_style='{force_style}'"
        elif os.path.splitext(subtitle)[1].lower() in (".ass", ".ssa"):
            vf = f"subtitles='{p}'"
        else:
            # SRT 没有样式表：按目标分辨率换算字号，别让 libass 默认画布把字放大好几倍
            vf = f"subtitles='{p}':force_style='{srt_force_style(font or '', tw, th)}'"
        if (tw, th) != (w, h):
            vf = f"scale={tw}:{th},{vf}"
        self.out_size = (tw, th)

        codec = (codec or "h264").lower()
        if codec not in ("h264", "hevc"):
            raise ValueError(f"不支持的编码格式：{codec}（可选 h264 / hevc）")
        nv_name = "h264_nvenc" if codec == "h264" else "hevc_nvenc"
        cpu_name = "libx264" if codec == "h264" else "libx265"
        cpu_tag = "x264" if codec == "h264" else "x265"
        nv_limit = H264_NVENC_MAX if codec == "h264" else HEVC_NVENC_MAX
        over_limit = max(tw, th) > nv_limit

        # NVDEC 硬解前缀：只加在 GPU 尝试上（CPU 软编的瓶颈是编码器，不靠解码提速）
        hw_prefix = None
        dec = {"hevc": "hevc_cuvid", "h264": "h264_cuvid"}.get(self.video_codec(video))
        if dec and _hwdec_available(self.ffmpeg, dec):
            hw_prefix = ["-c:v", dec]

        # CQ23 约对应 CRF20 的体积/观感（NVENC 同码率略逊，
        # 但烧字幕场景肉眼无差）
        nvenc_args = ["-c:v", nv_name, "-preset", "p4",
                      "-rc", "vbr", "-cq", "23", "-b:v", "0"]

        # (输入前缀, 编码参数, 界面展示用的标签)
        attempts: list = []
        if encoder in ("auto", "nvenc") and _nvenc_available(self.ffmpeg, nv_name):
            if over_limit and encoder == "nvenc":
                raise RuntimeError(
                    f"NVENC 无法编码 {tw}×{th} 的 {codec.upper()}：硬件单边上限 "
                    f"{nv_limit}（H.264 全系 NVIDIA GPU 都是 4096）。"
                    f"请改用 HEVC（可原尺寸硬编）或把合成分辨率降到 ≤{nv_limit}。")
            # auto 超限：直接跳过 NVENC，别先跑一次注定失败的尝试再回退
            if not over_limit:
                if hw_prefix:
                    attempts.append((hw_prefix, nvenc_args, "nvenc"))
                attempts.append(([], nvenc_args, "nvenc"))
        if encoder in ("auto", "x264"):
            threads = max(2, min(8, os.cpu_count() or 8))
            attempts.append((
                [], ["-threads", str(threads), "-c:v", cpu_name,
                     "-preset", "medium", "-crf", "20"], cpu_tag))
        if not attempts:
            raise RuntimeError("烧录失败：NVENC 不可用且未配置 CPU 回退")

        ghead = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        in_tail = ["-i", video, "-vf", vf, "-c:a", "copy"]

        last_err = ""
        has_nv = any(t == "nvenc" for _, _, t in attempts)
        for inp, enc_args, tag in attempts:
            # 阶段名：NVENC=烧录编码；仅 CPU 方案=CPU 编码；NVENC 失败后回退=CPU 回退
            cur_stage = (("CPU 回退" if has_nv else "CPU 编码")
                         if tag in ("x264", "x265") else "烧录编码")
            if progress_cb is None:
                # 无观测需求时保持原来的 run 路径，行为/输出完全不变
                cmd = ghead + inp + in_tail + enc_args + [out]
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
                if r.returncode == 0:
                    self.last_encoder = tag
                    self.last_codec = codec
                    return out
                last_err = (r.stderr or "")[-600:]
                continue

            # 带进度：-progress 写 stdout（机器可读），-nostats 关掉 stderr 统计。
            # 只多一路观测，编码参数与产物不变。
            pcmd = (ghead + ["-progress", "pipe:1", "-nostats"]
                    + inp + in_tail + enc_args + [out])
            duration = 0.0
            try:
                duration = float(self.duration(video) or 0)
            except Exception:
                duration = 0.0
            try:
                progress_cb({
                    "percent": 0.0 if duration > 0 else None,
                    "out_time": 0.0, "speed": "", "encoder": tag,
                    # NVENC 失败后的第二段尝试要让用户知道在走 CPU 回退
                    "stage": cur_stage,
                })
            except Exception:
                pass
            proc = subprocess.Popen(
                pcmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
            err_chunks: list = []

            def _drain(pipe=proc.stderr, sink=err_chunks):
                try:
                    for ln in pipe:
                        sink.append(ln)
                except Exception:
                    pass

            th = threading.Thread(target=_drain, daemon=True)
            th.start()

            sec, speed, last_emit = 0.0, "", 0.0
            try:
                for line in proc.stdout:
                    line = (line or "").strip()
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    got = progress_seconds(k, v)
                    if got is not None:
                        sec = got
                    elif k == "speed":
                        speed = v.strip()
                    elif k == "progress":
                        now = time.time()
                        if v.strip() == "end" or now - last_emit >= 0.2:
                            last_emit = now
                            pct = progress_percent(sec, duration)
                            if v.strip() == "end" and duration > 0:
                                pct = 100.0
                            try:
                                progress_cb({"percent": pct, "out_time": sec,
                                             "speed": speed, "encoder": tag,
                                             "stage": cur_stage})
                            except Exception:
                                pass
            except Exception:
                pass
            rc = proc.wait()
            th.join(timeout=1.0)
            if rc == 0:
                self.last_encoder = tag
                self.last_codec = codec
                return out
            last_err = ("".join(err_chunks))[-600:]
            # auto 模式下 NVENC 失败（分辨率超限、10bit 输入、驱动问题等）
            # 就试下一组 CPU 编码

        raise RuntimeError(f"烧录字幕失败：{last_err}")

    def mux_soft(self, video: str, subtitle: str, out: str, *, lang: str = "chi") -> str:
        """把字幕作为软字幕轨道封装进 MKV（不损画质，可开关）。"""
        return self.mux_multi(video, [(subtitle, lang)], out)

    def mux_multi(self, video: str, tracks: list, out: str,
                  *, default_lang: str = "") -> str:
        """把多条字幕轨封装进同一个 MKV，播放器可自由切换。

        tracks: [(字幕文件路径, 语言代码[, 轨道标题]), ...]
            第三项可选，不传时按语言码取默认标题（中文 / English…）。
            双语合成轨用 (路径, "und", "中英双语")。

        这才是「多语言合在一起」的正确形态——不是把两种语言塞进同一条字幕，
        而是各语言一条独立轨道，观众按需要开关。相比分开的文件，好处是
        只传一个文件、播放器里直接切、语言可任意组合显示。
        """
        if not tracks:
            raise ValueError("至少需要一条字幕轨")

        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", video]
        for t in tracks:
            cmd += ["-i", t[0]]

        # 主视频/音频按「视频 -> 音频 -> 原字幕」顺序映射：
        # 源 MP4 里音轨常排在视频前（-map 0 原样复制会把音频放成第 0 流），
        # 部分播放器/转码工具默认按第一个流当视频，统一成视频在前最稳。
        # 第一条字幕轨强制转为 SRT：混用 ass/srt 输入时，若直接 -c copy
        # 会出现 MKV 内轨道类型不一致、部分播放器不识别的问题
        cmd += ["-map", "0:v?", "-map", "0:a?", "-map", "0:s?"]
        for i in range(len(tracks)):
            cmd += ["-map", f"{i + 1}:0"]
        cmd += ["-c:v", "copy", "-c:a", "copy", "-c:s", "srt"]

        for i, t in enumerate(tracks):
            lang = t[1] if len(t) > 1 else ""
            custom = t[2] if len(t) > 2 else ""
            code = _iso3(lang)
            cmd += [f"-metadata:s:s:{i}", f"language={code}"]
            label = custom or _track_title(lang)
            if label:
                cmd += [f"-metadata:s:s:{i}", f"title={label}"]

        # 默认轨：优先用调用方指定，否则第一条
        default_idx = 0
        if default_lang:
            for i, t in enumerate(tracks):
                lang = t[1] if len(t) > 1 else ""
                if lang == default_lang:
                    default_idx = i
                    break
        for i in range(len(tracks)):
            cmd += [f"-disposition:s:{i}", "default" if i == default_idx else "0"]

        cmd += [out]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError(f"封装多轨软字幕失败：{(r.stderr or '')[-600:]}")
        return out


def is_media_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in (AUDIO_EXTS | VIDEO_EXTS)


def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS
