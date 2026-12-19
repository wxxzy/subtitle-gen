"""校对工作台的桥接层。

职责：
  - 把视频/音频通过本地 HTTP 服务（支持 Range）提供给界面播放
  - 读写字幕文件
  - 打开独立的工作台窗口

为什么要独立窗口而不是嵌在主界面里：
校对是个"沉浸式"的活，需要大的播放区和长的字幕列表。
做成独立窗口可以用满屏幕，也和"生成 → 校对"两阶段的工作流契合。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .mediaserve import get_server
from .subio import SubCue, find_subtitles, read_subtitle, write_subtitle

# 字幕样式默认值。CSS 浮层预览与 ASS 烧录共用这一份结构，
# 保证"预览什么样，合成出来就是什么样"。
DEFAULT_STYLE: Dict[str, Any] = {
    "font": "Microsoft YaHei",
    "font_size": 30,         # 默认 30 号；填 0 = 按分辨率自动推算
    "color": "#FFFFFF",
    "bold": False,
    "outline": 2,            # 描边宽度
    "outline_color": "#000000",  # 描边颜色：白字压白背景时靠它保证可读
    "shadow": 1,
    "position": "bottom",    # top | center | bottom（粗定位）
    "offset": 0,             # 上下微调，正数上移、负数下移（视频像素）
    "margin": 0,             # 0 = 自动（画面高度的 12%，避开底部进度条）
    # 烧录前把画面等比缩到不超过该高度；0=原尺寸。
    # H.264 NVENC 单边上限 4096（NVIDIA 全系如此），8K 源要保 H.264 + GPU
    # 就得缩到 ≤4096（1080×1920 / 2160×3840）；要原尺寸请选 hevc。
    "render_max_height": 1920,
    # 合成视频的编码格式：h264（兼容性最好）/ hevc（可原尺寸硬编 8K）
    "render_codec": "h264",
    "layers": {
        "src": {"enabled": True, "font_size": 0, "color": "#FFFFFF", "bold": False},
        "trans": {"enabled": True, "font_size": 0, "color": "#FFFFD7", "bold": False},
    },
    # 每条「附加字幕轨」的独立样式，按字幕文件名归档（主轨沿用上面的全局样式）。
    # 结构：[{key: 文件名, enabled, position, color, font_size, bold}]
    "track_styles": [],
}

from .paths import app_dir as _app_dir

APP_DIR = _app_dir()
REVIEW_HTML = os.path.join(APP_DIR, "webui", "review.html")

# 复用主界面的版本号工具：WebView2 会强缓存旧页面，
# 工作台窗口同理，不加版本号会出现"改了 review.html 但看到的还是旧界面"。
from .gui_main import versioned_url  # noqa: E402

# 传给工作台窗口的初始状态（窗口创建时前端会来取）
_INIT: Dict[str, Any] = {}
_INIT_LOCK = threading.Lock()

# 工作台未保存保护：dirty 由前端防抖同步上来，closing 回调与切换会话都以它为准。
# 放在模块级：open_review 与关闭回调都拿不到 ReviewApi 实例。
_REVIEW_FLAGS: Dict[str, Any] = {
    "dirty": False,
    "force_closing": False,
    "close_pending": False,
}
_FLAGS_LOCK = threading.Lock()

# 合成视频的真实进度：audio.burn 通过回调写这里，review.html 每 500ms 轮询。
# percent=None 表示总时长未知，前端退化为显示已用时。
_RENDER_STATE: Dict[str, Any] = {
    "running": False,
    "stage": "",
    "percent": None,
    "elapsed": 0.0,
    "speed": "",
    "started_at": 0.0,
    "output": "",
    "encoder": "",
    "error": "",
}
_RENDER_LOCK = threading.Lock()


def _render_update(**kw: Any) -> None:
    with _RENDER_LOCK:
        _RENDER_STATE.update(kw)


def _media_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg"):
        return "video"
    return "audio"


# 文件名后缀 -> 语种标签。生成的文件形如 视频.en.srt / 视频.zh-en.bilingual.srt
_LANG_LABELS = {
    "zh": "中文", "zh-cn": "简体中文", "zh-hans": "简体中文",
    "zh-tw": "繁体中文", "zh-hant": "繁体中文", "yue": "粤语",
    "en": "English", "ja": "日本語", "ko": "한국어",
    "fr": "Français", "de": "Deutsch", "es": "Español",
    "ru": "Русский", "pt": "Português", "it": "Italiano",
    "th": "ไทย", "vi": "Tiếng Việt", "ar": "العربية",
}


def subtitle_label(path: str) -> str:
    """从字幕文件名猜一个能看懂的语种标签（只用于界面展示）。"""
    name = os.path.basename(path or "")
    stem = os.path.splitext(name)[0].lower()
    if "bilingual" in stem:
        return "双语"
    parts = stem.split(".")
    for p in reversed(parts[1:]):        # 跳过视频主名
        if p in _LANG_LABELS:
            return _LANG_LABELS[p]
        if "-" in p:                     # 形如 zh-en
            pair = [_LANG_LABELS.get(x, x) for x in p.split("-") if x]
            if len(pair) > 1:
                return " / ".join(pair)
    return parts[-1] if len(parts) > 1 else "字幕"


def prepare(video_path: str, sub_path: str = "",
            sub_paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """准备一次校对会话：注册媒体、**找出全部同名字幕**、记录初始状态。

    多语种的关键：过去只挑一个字幕文件塞进 subPath，工作台就只认得一种语言。
    现在把「主界面刚产出的多份字幕」+「视频旁边的同名字幕」合并成 subPaths，
    前端会一条条载成独立的字幕轨，叠加显示。
    """
    video_path = os.path.abspath(video_path)
    url = ""
    if os.path.isfile(video_path):
        url = get_server().url_for(video_path)

    cands: List[str] = []
    # 1) 主界面传来的产出（最准，可能刚生成、还没被 find_subtitles 扫到）
    for p in (sub_paths or []):
        if p and os.path.isfile(p) and p.lower().endswith((".srt", ".vtt", ".ass")):
            cands.append(os.path.abspath(p))
    # 2) 视频同目录下的同名字幕
    for p in find_subtitles(video_path):
        cands.append(os.path.abspath(p))
    # 3) 显式指定的主字幕放在最前
    if sub_path and os.path.isfile(sub_path):
        cands.insert(0, os.path.abspath(sub_path))

    # 去重，保持顺序；双语文件排到最前，方便默认就看到「原文+译文」
    seen = set()
    ordered: List[str] = []
    for p in cands:
        key = os.path.normcase(p)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(p)
    ordered.sort(key=lambda p: (0 if "bilingual" in os.path.basename(p).lower() else 1,))
    # sort 是稳定的：同为 0/1 时保持上面的顺序，主字幕仍在最前

    primary = ordered[0] if ordered else ""
    with _INIT_LOCK:
        _INIT.clear()
        _INIT.update({
            "videoPath": video_path,
            "videoUrl": url,
            "subPath": primary,
            "subPaths": ordered,
            "mediaType": _media_type(video_path),
        })
    with _FLAGS_LOCK:
        _REVIEW_FLAGS["dirty"] = False
        _REVIEW_FLAGS["force_closing"] = False
        _REVIEW_FLAGS["close_pending"] = False
    return dict(_INIT)


class ReviewApi:
    """工作台窗口的 JS API。

    与主界面的 GuiApi 一样，**不能持有任何 .NET 对象**
    （pywebview 会递归扫描公开属性，导致 .NET 属性链无限递归刷警告）。
    """

    def __init__(self) -> None:
        # 波形缓存：key 是 (路径, 起点, 时长, 分辨率)。
        # 拖动/缩放时间轴会反复请求同一段，缓存能避免重复调用 ffmpeg。
        self._wave_cache: Dict[Tuple, List[int]] = {}
        self._wave_lock = threading.Lock()

    # ---------------------------------------------------------- 波形
    def get_waveform(self, path: str = "", start: float = 0.0,
                     duration: float = 0.0, pps: int = 100) -> Dict[str, Any]:
        """取指定区间的波形峰值。区间不传时取整条音频。"""
        from .waveform import extract_peaks

        if not path:
            with _INIT_LOCK:
                path = _INIT.get("videoPath", "")
        if not path or not os.path.isfile(path):
            return {"ok": False, "error": "找不到媒体文件"}

        # 时长上限：一次最多提 10 分钟，避免超长音频把界面拖死
        dur = float(duration or 0)
        if dur <= 0:
            try:
                from .audio import FFmpeg
                total = FFmpeg().duration(path)
                dur = max(0.0, total - start)
            except Exception:
                dur = 60.0
        dur = min(dur, 600.0)
        pps = max(10, min(400, int(pps or 100)))

        key = (os.path.abspath(path), round(start, 3), round(dur, 3), pps)
        with self._wave_lock:
            if key in self._wave_cache:
                peaks = self._wave_cache[key]
            else:
                peaks = []
        if not peaks:
            try:
                peaks = extract_peaks(path, start, dur, pps=pps)
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if not peaks:
                return {"ok": False, "error": "该文件没有可用的音轨"}
            with self._wave_lock:
                # 缓存不要无限增长
                if len(self._wave_cache) > 40:
                    self._wave_cache.clear()
                self._wave_cache[key] = peaks

        mx = max(peaks) or 1
        return {
            "ok": True,
            "start": start,
            "duration": dur,
            "pps": pps,
            "peak": mx,
            "peaks": peaks,
        }

    # ---------------------------------------------------------- 初始化
    def review_init(self) -> Dict[str, Any]:
        """前端启动时来取初始状态。"""
        with _INIT_LOCK:
            return dict(_INIT)

    # ---------------------------------------------------------- 未保存保护
    def set_review_dirty(self, dirty: bool) -> Dict[str, Any]:
        """前端防抖（120ms）同步「是否有未保存修改」，供关窗/切换会话判据使用。"""
        with _FLAGS_LOCK:
            _REVIEW_FLAGS["dirty"] = bool(dirty)
        return {"ok": True}

    def review_close_cancelled(self) -> Dict[str, Any]:
        """用户点了「取消」：复位守门，下次关闭还能再弹三选一。"""
        with _FLAGS_LOCK:
            _REVIEW_FLAGS["close_pending"] = False
        return {"ok": True}

    def force_close_review(self) -> Dict[str, Any]:
        """保存完成或用户放弃后关闭工作台。先置放行标志再 destroy。"""
        with _FLAGS_LOCK:
            _REVIEW_FLAGS["force_closing"] = True
            _REVIEW_FLAGS["close_pending"] = False
        w = _REVIEW_WIN.get("w")
        if w is None:
            with _FLAGS_LOCK:
                _REVIEW_FLAGS["force_closing"] = False
            return {"ok": False, "error": "窗口未就绪"}
        try:
            w.destroy()
            return {"ok": True}
        except Exception as e:
            # 回滚放行标志：destroy 失败后窗口还在，未保存保护不能就此失效
            with _FLAGS_LOCK:
                _REVIEW_FLAGS["force_closing"] = False
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ---------------------------------------------------------- 文件选择
    def pick_subtitle(self) -> Optional[Dict[str, Any]]:
        """选一个字幕文件并返回解析结果。"""
        r = _pick_file(
            "字幕文件 (*.srt;*.vtt)", "所有文件 (*.*)"
        )
        if not r:
            return None
        return self.load_subtitle(r)

    def load_subtitle(self, path: str) -> Optional[Dict[str, Any]]:
        try:
            cues = read_subtitle(path)
            p = os.path.abspath(path)
            return {
                "path": p,
                "label": subtitle_label(p),
                "cues": [c.to_dict() for c in cues],
            }
        except Exception:
            return None

    def get_track_files(self) -> Dict[str, Any]:
        """列出本次会话会自动叠加的字幕轨（前端逐个 load_subtitle）。"""
        with _INIT_LOCK:
            paths = list(_INIT.get("subPaths") or [])
        return {
            "ok": True,
            "files": [{"path": p, "label": subtitle_label(p)} for p in paths],
        }

    def pick_subtitles(self) -> List[Dict[str, Any]]:
        """再选一个或多个字幕文件，追加成新的字幕轨（可一次选多个语种）。"""
        r = _pick_file_multi(
            "字幕文件 (*.srt;*.vtt)", "所有文件 (*.*)"
        )
        out = []
        for p in r:
            item = self.load_subtitle(p)
            if item:
                out.append(item)
        return out

    def open_video(self) -> Optional[Dict[str, Any]]:
        """选一个视频/音频文件，返回可播放的 URL。"""
        r = _pick_file(
            "视频 (*.mp4;*.mkv;*.mov;*.avi;*.flv;*.wmv;*.webm;*.m4v;*.ts)",
            "音频 (*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg;*.opus)",
            "所有文件 (*.*)  (媒体文件)",
        )
        if not r:
            return None
        u = get_server().url_for(r)
        # 顺手找同名字幕
        subs = find_subtitles(r)
        return {
            "path": os.path.abspath(r),
            "url": u,
            "mediaType": _media_type(r),
            "siblings": [os.path.abspath(s) for s in subs],
        }

    # ---------------------------------------------------------- 保存
    def save_subtitle(self, path: str, cues: List[Dict[str, Any]]) -> Dict[str, Any]:
        """把编辑后的字幕写回文件。写前自动备份一次，防止误操作丢内容。"""
        try:
            if not path:
                return {"ok": False, "error": "路径为空"}
            items: List[SubCue] = []
            for i, c in enumerate(cues or [], 1):
                items.append(SubCue(
                    start=float(c.get("start", 0.0)),
                    end=float(c.get("end", 0.0)),
                    text=str(c.get("text", "")),
                    index=i,
                ))
            # 按时间排序并修掉交叉，保证输出合法
            items.sort(key=lambda x: x.start)
            for i in range(len(items) - 1):
                if items[i].end > items[i + 1].start + 1e-6:
                    items[i].end = max(items[i].start + 0.1, items[i + 1].start - 0.02)
            for it in items:
                if it.end <= it.start:
                    it.end = it.start + 0.5

            # 备份原文件（只留一份，避免堆积）
            if os.path.isfile(path):
                try:
                    bak = path + ".bak"
                    with open(path, "rb") as src, open(bak, "wb") as dst:
                        dst.write(src.read())
                except OSError:
                    pass

            write_subtitle(path, items)
            return {"ok": True, "path": os.path.abspath(path)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def save_as(self, cues: List[Dict[str, Any]]) -> Dict[str, Any]:
        """另存为。"""
        r = _save_file("字幕文件 (*.srt)", "所有文件 (*.*)")
        if not r:
            return {"ok": False, "error": "未选择路径"}
        return self.save_subtitle(r, cues)

    # ---------------------------------------------------------- 字幕样式与合成

    def _style_path(self) -> str:
        """样式与字幕同目录存放，字幕换位置样式跟着走。"""
        with _INIT_LOCK:
            sub = _INIT.get("subPath", "")
        return (sub + ".style.json") if sub else ""

    def get_style(self) -> Dict[str, Any]:
        p = self._style_path()
        if p and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f) or {}
                merged = dict(DEFAULT_STYLE)
                merged.update(data)
                # 旧样式文件升级（用 outline_color 判断新旧）：
                #   - 补默认黑边
                #   - 老版本「0 号=自动」换成新默认 30 号
                if "outline_color" not in data:
                    merged["outline_color"] = DEFAULT_STYLE["outline_color"]
                    if not data.get("font_size"):
                        merged["font_size"] = DEFAULT_STYLE["font_size"]
                merged.setdefault("offset", DEFAULT_STYLE["offset"])
                merged.setdefault("outline_color", DEFAULT_STYLE["outline_color"])
                merged.setdefault("render_max_height", DEFAULT_STYLE["render_max_height"])
                merged.setdefault("render_codec", DEFAULT_STYLE["render_codec"])
                # 分层字段逐个补齐，旧样式文件也能用
                layers = dict(DEFAULT_STYLE["layers"])
                for k, v in (data.get("layers") or {}).items():
                    layers[k] = {**DEFAULT_STYLE["layers"].get(k, {}), **(v or {})}
                merged["layers"] = layers
                ts = data.get("track_styles")
                merged["track_styles"] = ts if isinstance(ts, list) else []
                return {"ok": True, "style": merged, "path": p}
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}",
                        "style": dict(DEFAULT_STYLE)}
        return {"ok": True, "style": dict(DEFAULT_STYLE), "path": p}

    def save_style(self, style: Dict[str, Any]) -> Dict[str, Any]:
        p = self._style_path()
        if not p:
            return {"ok": False, "error": "请先加载字幕文件"}
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(style or {}, f, ensure_ascii=False, indent=2)
            return {"ok": True, "path": p}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def encoder_info(self, codec: str = "h264",
                     max_height: Optional[int] = None) -> Dict[str, Any]:
        """合成前预判本次会用 GPU（NVENC）还是 CPU 编码，供界面提前提示。

        max_height: 界面选定的合成分辨率上限（0/None=原尺寸）。带上它和实际
        视频尺寸才能判断「H.264 + 原尺寸」这类超出 NVENC 单边 4096 上限的情况，
        否则只能看到编码器可用就误报 GPU。
        """
        try:
            from .audio import FFmpeg, fit_size
            ff = FFmpeg()
            w = h = 0
            with _INIT_LOCK:
                video = _INIT.get("videoPath", "")
            if video and os.path.isfile(video):
                try:
                    w, h = ff.video_size(video)
                except Exception:
                    w = h = 0
            out_w, out_h = fit_size(w, h, int(max_height or 0))
            info = ff.plan_encoder(codec=codec or "h264",
                                   width=out_w, height=out_h)
            return {"ok": True, **info}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def render_progress(self) -> Dict[str, Any]:
        """合成进度快照。percent 为 None 时前端显示已用时（真实进度不可用）。"""
        with _RENDER_LOCK:
            s = dict(_RENDER_STATE)
        if s.get("running") and s.get("started_at"):
            s["elapsed"] = max(0.0, time.time() - s["started_at"])
        return s

    def render_video(self, style: Dict[str, Any], cues: List[Dict[str, Any]],
                     out_path: str = "",
                     tracks: Optional[List[Dict[str, Any]]] = None,
                     max_height: Optional[int] = None,
                     codec: Optional[str] = None) -> Dict[str, Any]:
        """按当前样式和（可能已编辑的）字幕合成硬字幕视频。

        走 ASS 而不是 SRT + force_style：ASS 自带样式表，libass 直接读它，
        所以预览里调的字体/颜色/位置就是最终视频里的效果。

        传了 tracks 就走「多字幕轨」：每条轨一份 Style，位置/颜色/字号各自独立，
        同位置的轨自动堆叠。前端已经把主轨（可编辑）拆成原文/译文两条轨传过来，
        所以这里只需把全局样式补进每条轨即可。
        """
        try:
            from .audio import FFmpeg
            from .formats import to_ass, to_ass_tracks
            from .segmenter import Cue

            start = time.time()
            _render_update(running=True, stage="生成字幕", percent=None,
                           elapsed=0.0, speed="", started_at=start,
                           output="", encoder="", error="")

            # 防呆：前端曾把 tracks 当成第 3 个参数传进来（历史调用顺序），
            # 结果被当成输出路径交给 FFmpeg，直接 TypeError -> "合成失败"。
            # 这里做一次归一化，两种调用顺序都不会再炸。
            if isinstance(out_path, (list, tuple)) and not tracks:
                tracks, out_path = list(out_path), ""

            with _INIT_LOCK:
                video = _INIT.get("videoPath", "")
            if not video or not os.path.isfile(video):
                _render_update(running=False, error="找不到视频文件")
                return {"ok": False, "error": "找不到视频文件"}

            cfg = style or {}
            ff = FFmpeg()
            w, h = ff.video_size(video)
            ass_path = os.path.splitext(video)[0] + ".preview.ass"

            if tracks:
                specs = []
                for t in tracks:
                    st = dict(t.get("style") or {})
                    # 兼容前端把样式字段平铺在轨对象上的写法
                    for k in ("enabled", "position", "color", "font_size", "bold",
                              "font", "outline", "outline_color", "shadow",
                              "margin", "offset"):
                        if k in t and k not in st:
                            st[k] = t[k]
                    st.setdefault("font", cfg.get("font") or "Microsoft YaHei")
                    st.setdefault("outline", cfg.get("outline", 2))
                    st.setdefault("shadow", cfg.get("shadow", 1))
                    st.setdefault("margin", cfg.get("margin", 0))
                    specs.append({"cues": t.get("cues") or [], "style": st})
                content = to_ass_tracks(
                    specs, width=w, height=h,
                    font=cfg.get("font") or "Microsoft YaHei",
                    fontsize=int(cfg.get("font_size") or 0),
                    outline=int(cfg.get("outline") or 0),
                    shadow=int(cfg.get("shadow") or 0),
                    margin=int(cfg.get("margin") or 0),
                )
                n_tracks = len(specs)
            else:
                # 旧调用（单轨）：行为完全不变
                items: List[Cue] = []
                for c in cues or []:
                    # 工作台的字幕是单条 text，双语时两行：原文 \n 译文
                    parts = str(c.get("text", "")).split("\n")
                    src = [parts[0]] if parts and parts[0].strip() else []
                    trans = parts[1:] if len(parts) > 1 else []
                    items.append(Cue(
                        start=float(c.get("start", 0.0)),
                        end=float(c.get("end", 0.0)),
                        lines=[x for x in src if x.strip()],
                        trans_lines=[x for x in trans if x.strip()],
                    ))
                if not items:
                    _render_update(running=False, error="没有字幕内容可合成")
                    return {"ok": False, "error": "没有字幕内容可合成"}
                content = to_ass(items, width=w, height=h, style=cfg)
                n_tracks = 1

            with open(ass_path, "w", encoding="utf-8") as f:
                f.write(content)

            out = out_path or (os.path.splitext(video)[0] + ".styled.mp4")
            # 分辨率上限：样式里存的是界面设置，显式参数优先（便于命令行/测试覆盖）。
            if max_height is None:
                max_height = int(cfg.get("render_max_height") or 0)
            use_codec = (codec or cfg.get("render_codec") or "h264").lower()
            _render_update(stage="烧录编码", percent=None)

            def _progress(info: Dict[str, Any]) -> None:
                _render_update(percent=info.get("percent"),
                               stage=info.get("stage") or "烧录编码",
                               elapsed=time.time() - start,
                               speed=info.get("speed") or "",
                               encoder=info.get("encoder") or "")

            ff.burn(video, ass_path, out, max_height=int(max_height or 0),
                    codec=use_codec, progress_cb=_progress)
            _render_update(running=False, stage="完成", percent=100.0,
                           elapsed=time.time() - start, speed="",
                           output=os.path.abspath(out),
                           encoder=getattr(ff, "last_encoder", ""), error="")
            return {
                "ok": True,
                "path": os.path.abspath(out),
                "ass": os.path.abspath(ass_path),
                "tracks": n_tracks,
                # 告诉界面实际用的编码器（NVENC=GPU，x264=CPU）
                "encoder": getattr(ff, "last_encoder", ""),
                "codec": getattr(ff, "last_codec", use_codec),
                "size": getattr(ff, "out_size", (0, 0)),
                "elapsed": round(time.time() - start, 1),
            }
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            _render_update(running=False, error=msg)
            return {"ok": False, "error": msg}

    def reveal(self, path: str) -> Dict[str, Any]:
        """在资源管理器中定位文件。"""
        try:
            p = os.path.abspath(path)
            if os.path.isfile(p):
                import subprocess
                subprocess.Popen(["explorer", "/select,", p])
                return {"ok": True}
            d = os.path.dirname(p) if os.path.splitext(p)[1] else p
            if os.path.isdir(d):
                os.startfile(d)  # noqa: S606
                return {"ok": True}
            return {"ok": False, "error": "路径不存在"}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}


    def reveal_strict(self, path: str) -> Dict[str, Any]:
        """打开输出目录并选中文件；文件不存在时明确报错。

        现有 reveal 在文件缺失但父目录存在时会静默打开目录并返回成功，
        合成结果的「打开输出目录」不能这样——会让用户以为文件还在。
        """
        try:
            p = os.path.abspath(path)
            if not os.path.isfile(p):
                return {"ok": False, "error": "输出文件不存在（可能已被移动或删除）"}
            import subprocess
            subprocess.Popen(["explorer", "/select,", p])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- 对话框

def _dialog_type(kind: str) -> int:
    """对话框类型常量：优先 pywebview 新 API（FileDialog.*），旧版本回退。"""
    import webview
    fd = getattr(webview, "FileDialog", None)
    if fd is not None and hasattr(fd, kind):
        return int(getattr(fd, kind))
    return int(getattr(webview, kind + "_DIALOG"))


def _pick_file(*file_types: str) -> str:
    """打开文件选择对话框。取窗口引用时容错，避免工作台被孤立。"""
    try:
        import webview
        w = _window()
        if w is None:
            return ""
        r = w.create_file_dialog(_dialog_type("OPEN"), allow_multiple=False,
                                 file_types=file_types)
        if not r:
            return ""
        return r[0] if isinstance(r, (list, tuple)) else str(r)
    except Exception:
        return ""


def _pick_file_multi(*file_types: str) -> List[str]:
    """多选文件对话框，用于一次性追加多个语种的字幕轨。"""
    try:
        import webview
        w = _window()
        if w is None:
            return []
        r = w.create_file_dialog(_dialog_type("OPEN"), allow_multiple=True,
                                 file_types=file_types)
        if not r:
            return []
        if isinstance(r, (list, tuple)):
            return [str(x) for x in r]
        return [str(r)]
    except Exception:
        return []


def _save_file(*file_types: str) -> str:
    try:
        w = _window()
        if w is None:
            return ""
        r = w.create_file_dialog(_dialog_type("SAVE"), save_filename="字幕.srt",
                                 file_types=file_types)
        if not r:
            return ""
        return r[0] if isinstance(r, (list, tuple)) else str(r)
    except Exception:
        return ""


# 工作台窗口引用（模块级，避开 pywebview 的属性扫描）。
# created 是「已经注册过窗口」的 Python 侧标记 —— 不要用 evaluate_js 探测存活：
# webview.start() 之后调用 create_window() 只是把窗口排进 GUI 队列，此刻
# w.gui 还是 None，evaluate_js 会抛异常；若据此判定为死窗口再新建，
# 每点一次就排一个，主循环稍后批量弹出 —— 正是"延时后突然开一堆"的根因。
_REVIEW_WIN: Dict[str, Any] = {"w": None, "created": False}
_REVIEW_LOCK = threading.Lock()


def set_review_window(w) -> None:
    _REVIEW_WIN["w"] = w
    _REVIEW_WIN["created"] = w is not None


def _window_ready(w) -> bool:
    """窗口是否已被 GUI 主循环真正创建（排队阶段 gui 为 None）。"""
    return w is not None and getattr(w, "gui", None) is not None


def _window():
    """优先用工作台窗口，其次用主界面窗口。"""
    if _REVIEW_WIN.get("w") is not None:
        return _REVIEW_WIN["w"]
    try:
        from .gui import get_window
        return get_window()
    except Exception:
        return None


def _review_log(msg: str) -> None:
    """工作台侧的异常留痕（与主窗口共用 gui_error.log）。"""
    try:
        from .paths import app_dir
        with open(os.path.join(app_dir(), "gui_error.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] review: {msg}\n")
    except Exception:
        pass


def _popup_close_guard(w) -> None:
    """子线程里弹三选一。

    弹不出来（页面重载中/旧缓存没有该函数）时写日志并放行关闭：
    close_pending 若一直挂着，窗口会变得永远关不掉，比丢一次编辑更糟。
    """
    ok = False
    try:
        ok = w.evaluate_js(
            "typeof window.showCloseGuard === 'function' "
            "? (window.showCloseGuard(), true) : false")
    except Exception as e:
        _review_log(f"关闭守门弹窗失败：{type(e).__name__}: {e}")
    if ok:
        return
    _review_log("关闭守门弹窗未执行（页面可能仍在加载），按放行关闭处理")
    with _FLAGS_LOCK:
        _REVIEW_FLAGS["close_pending"] = False
        _REVIEW_FLAGS["force_closing"] = True
    try:
        w.destroy()
    except Exception as e:
        # 与 force_close_review 对称：窗口没关掉就必须回滚放行标志，
        # 否则此后所有关闭都会绕过 dirty 守门。
        _review_log(f"兜底关闭失败：{type(e).__name__}: {e}")
        with _FLAGS_LOCK:
            _REVIEW_FLAGS["force_closing"] = False


def _on_review_closed(*_args) -> None:
    set_review_window(None)
    with _FLAGS_LOCK:
        _REVIEW_FLAGS["dirty"] = False
        _REVIEW_FLAGS["force_closing"] = False
        _REVIEW_FLAGS["close_pending"] = False


def _on_review_closing(*_args) -> bool:
    """关闭工作台时若有未保存修改，交前端三选一（保存 / 放弃 / 取消）。

    与主窗口 closing 同理：回调在 UI 线程内联执行，这里只置标志并返回
    False；弹窗交给子线程 evaluate_js，避免同步调用自锁死锁。
    """
    with _FLAGS_LOCK:
        if _REVIEW_FLAGS["force_closing"]:
            return True
        if not _REVIEW_FLAGS["dirty"]:
            return True
        if _REVIEW_FLAGS["close_pending"]:
            return False
        _REVIEW_FLAGS["close_pending"] = True
    w = _REVIEW_WIN.get("w")
    if w is None:
        return True
    threading.Thread(
        target=lambda: _popup_close_guard(w),
        daemon=True, name="review-close-guard",
    ).start()
    return False


def open_review(video_path: str, sub_path: str = "",
                sub_paths: Optional[List[str]] = None,
                force: bool = False) -> Dict[str, Any]:
    """打开校对工作台。sub_paths 为该视频的全部语种字幕。

    关键点：**复用同一个工作台窗口**。旧实现每次点击都 create_window，
    点几次就堆几个窗口；更糟的是 _INIT 是模块级单例，后开的窗口会把
    前面窗口的会话数据覆盖掉，两个窗口互相串字幕。现在改为：
      更新 _INIT -> 让已有窗口重新加载页面 -> 前端 boot() 自己取新会话。
    只有窗口确实已关闭时才新建，避免窗口泄漏。

    force=False 且当前会话有未保存修改时返回 need_confirm，**不改写 _INIT**
    （否则用户取消后波形/合成会指向新视频），由主窗口确认后带 force=True 重入。
    """
    if not os.path.isfile(REVIEW_HTML):
        return {"ok": False, "error": "工作台界面文件缺失"}

    import webview
    title = "字幕校对 · " + os.path.basename(video_path or "未选择视频")
    url = versioned_url(REVIEW_HTML)

    # 锁内只做「判断是否已创建 + 必要时注册窗口」，绝不在锁里碰 GUI 调用
    # （evaluate_js/load_url 要等 GUI 主循环，锁里调用会死锁）。
    # 关键：created 一旦为 True 就绝不再次 create_window，哪怕窗口还在排队。
    with _REVIEW_LOCK:
        w = _REVIEW_WIN.get("w")
        reuse = w is not None and bool(_REVIEW_WIN.get("created"))
        if reuse and not force:
            with _FLAGS_LOCK:
                if _REVIEW_FLAGS["dirty"]:
                    return {"ok": False, "need_confirm": True}
        prepare(video_path, sub_path, sub_paths)
        if not reuse:
            w = webview.create_window(
                title,
                url,
                js_api=ReviewApi(),
                width=1360,
                height=880,
                min_size=(980, 620),
                background_color="#eef1f6",
                text_select=True,   # 校对要能选中文本
            )
            # 关窗后清标记并复位守门；关闭时若有未保存修改，交前端三选一
            try:
                w.events.closed += _on_review_closed
                w.events.closing += _on_review_closing
            except Exception:
                pass
            set_review_window(w)

    if reuse:
        try:
            w.set_title(title)
        except Exception:
            pass
        if _window_ready(w):
            # 窗口已经真正建好：主动刷新到新会话。排队中的窗口不用管 ——
            # 它加载页面时 boot() 会读刚更新的 _INIT，自动就是最新字幕。
            try:
                w.load_url(url)
                for act in ("restore", "show", "focus"):
                    try: getattr(w, act)()
                    except Exception: pass
            except Exception:
                pass
    return {"ok": True}
