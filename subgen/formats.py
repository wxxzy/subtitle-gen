"""字幕格式输出：SRT / VTT / ASS / LRC / TXT。"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence

from .segmenter import Cue


def fmt_ts(seconds: float, *, sep: str = ",", with_hours: bool = True) -> str:
    """秒 -> 00:00:00,000 形式。"""
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    if with_hours:
        return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"
    return f"{m:02d}:{s:02d}{sep}{ms:03d}"


def fmt_ass_ts(seconds: float) -> str:
    """ASS 用 0:00:00.00（百分秒）。"""
    if seconds < 0:
        seconds = 0.0
    cs = int(round(seconds * 100))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


# ---------------------------------------------------------------- SRT / VTT

def _cue_body(c: Cue) -> str:
    """单语/双语共用的文本块。

    双语时原文在上译文在下——这是行业惯例（观众视线先落在母语）。
    """
    if c.trans_lines:
        return "\n".join(list(c.lines) + list(c.trans_lines))
    return c.text


def to_srt(cues: Sequence[Cue], *, sep: str = ",") -> str:
    out = []
    for i, c in enumerate(cues, 1):
        out.append(str(i))
        out.append(f"{fmt_ts(c.start, sep=sep)} --> {fmt_ts(c.end, sep=sep)}")
        out.append(_cue_body(c))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_vtt(cues: Sequence[Cue]) -> str:
    out = ["WEBVTT", ""]
    for i, c in enumerate(cues, 1):
        out.append(str(i))
        out.append(
            f"{fmt_ts(c.start, sep='.')} --> {fmt_ts(c.end, sep='.')}"
        )
        out.append(_cue_body(c))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------- ASS

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.601
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},{color},&H000000FF,{outline_color},&H80000000,{bold},0,0,0,100,100,0,0,1,{outline},{shadow},{align},20,20,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# 常见中文字体回退顺序（Windows 优先微软雅黑）
DEFAULT_FONTS = ("Microsoft YaHei", "微软雅黑", "Noto Sans CJK SC", "Source Han Sans SC", "Arial")


UI_REF_HEIGHT = 1080


def ui_scale(height: int) -> float:
    """界面尺寸 -> ASS 尺寸的换算倍率。

    样式面板里的字号/描边是按常见 1080p 直觉填的（比如 50 号字、
    10px 描边）。ASS 的 Fontsize/Outline 是 PlayRes 虚拟画布上的绝对像素，
    视频分辨率越高，同样的数字显示出来就越小：4320x7680 的竖屏视频里，
    50 号字只占画面高度的 0.65%，几乎看不见。

    所以生成 ASS 时按 height/1080 等比放大。auto_fontsize() 本身已按画面
    比例算过，不再重复缩放。offset（上下微调）保持原始像素语义不变。
    """
    # 只放大、不缩小：高于 1080p 才等比放大；低于 1080p 保持界面原值，
    # 避免小分辨率视频上的字反而变得更小（那会引入新的"看不见"）。
    return max(1.0, float(height) / float(UI_REF_HEIGHT))


def auto_fontsize(width: int, height: int) -> int:
    """未指定字号时按画面推算。竖屏要额外受宽度约束，否则一行字会溢出。"""
    if width < height:
        usable = width * 0.84
        by_width = usable / 20          # 每行最多 20 个字
        by_height = height * 0.045
        size = int(min(by_width, by_height))
    else:
        size = int(height * 0.05)
    return max(14, size)


# 自动底部边距（占画面高度的比例）。
# 旧值是 5%（720×1280 只有 64px），不少播放器底部进度条/控制栏、
# 手机端短视频平台的文案区会盖到字幕；提到 17% 让字幕整体上移避开，
# 同时仍靠画面下方、不挡主体内容。ASS / SRT 换算 / 校对页预览共用此比例。
AUTO_MARGIN_V_RATIO = 0.17


def auto_margin_v(height: int) -> int:
    """未指定边距时按画面推算底部安全边距（ASS/PlayRes 像素）。"""
    return max(24, int(round(float(height) * AUTO_MARGIN_V_RATIO)))


def ass_color(hex_color: str) -> str:
    """CSS #RRGGBB -> ASS &H00BBGGRR&（ASS 用 BGR，不是 RGB）。"""
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) != 6:
        return "&H00FFFFFF&"
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return "&H00FFFFFF&"
    return f"&H00{b:02X}{g:02X}{r:02X}&"


def to_ass(
    cues: Sequence[Cue],
    *,
    width: int = 1920,
    height: int = 1080,
    font: str = "Microsoft YaHei",
    fontsize: int = 0,
    outline: int = 2,
    shadow: int = 1,
    style: Optional[dict] = None,
) -> str:
    """生成 ASS。fontsize 为 0 时按画面尺寸自动推算。

    字号必须**同时**受高和宽约束。只按高度算会在竖屏视频上翻车：
    720x1280 的竖屏按高度得 64px，20 个汉字就是 1280px 宽，直接溢出屏幕外。
    所以取「高度换算值」和「宽度约束值」中较小的那个。

    双语用**单事件 + 内联字号覆盖**实现，而不是拆成两条 Event：
      原文（正常字号）\\N {\\fs 小号}译文
    这样两种语言永远紧贴成块，且各条字幕行数不同时也不会错位——
    如果拆成两条 Event 并靠 MarginV 定位，1 行和 2 行译文的字幕
    会呈现不同的堆叠高度，看起来一跳一跳的。
    """
    # ---------- 可选样式覆盖 ----------
    # 不传 style 时走原来的推算与硬编码，行为与旧版完全一致。
    # 传了才启用颜色/加粗/位置等新能力（校对工作台的样式面板用）。
    cfg = style or {}
    layers = cfg.get("layers", {}) or {}
    src_layer = layers.get("src", {}) or {}
    trans_layer = layers.get("trans", {}) or {}

    def pick(key: str, original, fallback):
        if key in src_layer:
            return src_layer[key]
        if key in cfg:
            return cfg[key]
        return original

    if cfg:
        font = str(pick("font", font, font))
        configured_size = pick("font_size", 0, 0)
        if configured_size:
            fontsize = int(configured_size)
        outline = int(pick("outline", outline, outline))
        shadow = int(pick("shadow", shadow, shadow))
        bold = 1 if pick("bold", False, False) else 0
        color = ass_color(pick("color", "#FFFFFF", "#FFFFFF"))
        align = {"top": 8, "center": 5, "bottom": 2}.get(
            str(cfg.get("position", "bottom")), 2)
        # 0 = 自动（界面默认），不要当成贴边
        margin_v = int(cfg.get("margin") or auto_margin_v(height))
        # 上下微调（正数上移）。居中用 Alignment=5，MarginV 不参与定位，
        # 所以旧单轨接口只在顶/底生效；工作台走 to_ass_tracks，三种位置都支持。
        offset = int(cfg.get("offset") or 0)
        if offset:
            margin_v = max(0, margin_v + offset) if align == 2 \
                else max(0, margin_v - offset) if align == 8 else margin_v
    else:
        bold = 0
        color = "&H00FFFFFF&"
        align = 2
        margin_v = auto_margin_v(height)

    # 描边颜色：白字压在白背景上时，靠这一圈颜色把字"抠"出来。
    # 不传 style 时保持旧版黑边，行为不变。
    outline_color = (ass_color(cfg.get("outline_color") or "#000000")
                     if cfg else "&H00000000&")

    scale_h = ui_scale(height)
    if fontsize <= 0:
        fontsize = auto_fontsize(width, height)   # 已按画面比例算，不重复缩放
    else:
        # 界面填的字号是 1080p 等效值，按视频高度等比放大
        fontsize = max(1, int(round(fontsize * scale_h)))
    outline = max(0, int(round(outline * scale_h))) if outline > 0 else 0
    shadow = max(0, int(round(shadow * scale_h))) if shadow > 0 else 0

    trans_fs = trans_layer.get("font_size")
    tsize = (max(1, int(round(int(trans_fs) * scale_h))) if trans_fs
             else max(12, int(fontsize * 0.82)))
    tcolor = ass_color(trans_layer.get("color", "#FFFFD7"))
    tbold = 1 if trans_layer.get("bold", False) else 0

    head = ASS_HEADER.format(
        w=width,
        h=height,
        font=font,
        size=fontsize,
        color=color.rstrip("&"),   # 与旧版样式行格式完全一致
        outline_color=outline_color.rstrip("&"),
        bold=bold,
        outline=outline,
        shadow=shadow,
        align=align,
        margin_v=margin_v,
    )

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")

    # 译文用内联覆盖：字号 / 颜色 / 加粗可独立设置。
    # 仍保持"单 Event 两行"，避免拆成两条 Event 后行数变化导致字幕跳动。
    trans_tag = f"{{\\fs{tsize}\\c{tcolor}\\b{tbold}}}"

    show_src = src_layer.get("enabled", True)
    show_trans = trans_layer.get("enabled", True)

    lines = []
    for c in cues:
        parts = []
        if show_src and c.lines:
            parts.append("\\N".join(esc(l) for l in c.lines))
        if show_trans and c.trans_lines:
            # 原文在上、译文在下，与 SRT/VTT 的顺序保持一致
            parts.append(trans_tag + "\\N".join(esc(l) for l in c.trans_lines))
        body = "\\N".join(parts)
        if not body:
            continue
        lines.append(
            f"Dialogue: 0,{fmt_ass_ts(c.start)},{fmt_ass_ts(c.end)},Default,,0,0,0,,{body}"
        )
    return head + "\n".join(lines) + "\n"


ASS_TRACKS_HEADER = """[Script Info]
ScriptType: v4.00+
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.601
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

ASS_STYLE_LINE = (
    "Style: {name},{font},{size},{color},&H000000FF,{outline_color},&H80000000,"
    "{bold},0,0,0,100,100,0,0,1,{outline},{shadow},{align},20,20,{margin_v},1"
)


def to_ass_tracks(
    tracks: Sequence[Dict[str, Any]],
    *,
    width: int = 1920,
    height: int = 1080,
    font: str = "Microsoft YaHei",
    fontsize: int = 0,
    outline: int = 2,
    shadow: int = 1,
    margin: int = 0,
) -> str:
    """把**多条字幕轨**合成一份 ASS —— 预览里叠几层，烧出来就是几层。

    每条轨可以有自己的语言内容、颜色、字号、加粗和位置：
      tracks = [
        {"cues": [{"start":0,"end":2,"text":"Hello"}, ...],
         "style": {"enabled":True,"position":"bottom","font_size":0,
                   "font_scale":0.82,  # 可选：font_size=0 时相对主字号的比例
                   "color":"#FFFFFF","outline_color":"#000000","bold":False}},
        ...
      ]

    为什么每轨一个 Style 而不是一个 Style + 内联覆盖：
      内联标签作用在 Dialogue 上，位置（Alignment/MarginV）却属于 Style，
      没法逐条改。多轨要保证"英文在顶、中文在底"这种布局，只能各给一份样式。

    同一位置的多轨会自动堆叠（靠 MarginV 累加错开），避免互相盖住：
      - bottom：先列出的轨在**上方**（原文在上、译文在下的行业惯例）
      - top / center：先列出的轨在**上方**
    堆叠高度按每轨「最大行数 × 字号 × 1.5」预估并固定，行数变化时不会跳动。
    """
    scale_h = ui_scale(height)
    base = (max(1, int(round(fontsize * scale_h))) if fontsize and fontsize > 0
            else auto_fontsize(width, height))  # 界面字号=1080p 等效，按比例放大
    margin_v = int(margin) if margin else auto_margin_v(height)

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")

    specs: List[Dict[str, Any]] = []
    for i, t in enumerate(tracks or []):
        st = t.get("style") or {}
        if st.get("enabled") is False:
            continue
        raw = t.get("cues") or []
        # 统一成 (start, end, text) —— 前端传 dict，内部也可能传 Cue
        cues = []
        for c in raw:
            if isinstance(c, dict):
                txt = str(c.get("text", "")).strip()
                cs, ce = float(c.get("start", 0)), float(c.get("end", 0))
            else:
                txt = str(getattr(c, "text", "")).strip()
                cs, ce = float(getattr(c, "start", 0)), float(getattr(c, "end", 0))
            if txt:
                cues.append((cs, ce, txt))
        if not cues:
            continue

        # font_size=0 时按主字号缩放（译文默认 0.82 倍），未指定比例就用 1:1
        # 显式字号也是界面填的 1080p 等效值，同样按比例放大
        scale = float(st.get("font_scale") or 1)
        own_fs = st.get("font_size")
        size = (max(1, int(round(int(own_fs) * scale_h))) if own_fs
                else int(round(base * scale))) or base
        max_lines = max(1, max(len(x[2].split("\n")) for x in cues))
        specs.append({
            "idx": i,
            "style_name": f"TRK{i}",
            "cues": cues,
            "font": str(st.get("font") or font),
            "size": size,
            "color": ass_color(st.get("color", "#FFFFFF")),
            "outline_color": ass_color(st.get("outline_color", "#000000")),
            "bold": 1 if st.get("bold") else 0,
            "outline": max(0, int(round(int(st.get("outline", outline)) * scale_h))),
            "shadow": max(0, int(round(int(st.get("shadow", shadow)) * scale_h))),
            "position": str(st.get("position") or "bottom"),
            # 上下微调：正数上移、负数下移（单位=视频像素，按原始分辨率）
            "offset": int(st.get("offset") or 0),
            "row_h": int(round(size * 1.5 * max_lines)),
        })

    # ---- 按位置分组算垂直偏移 ----
    groups: Dict[str, List[Dict[str, Any]]] = {"top": [], "center": [], "bottom": []}
    for s in specs:
        groups[s["position"] if s["position"] in groups else "bottom"].append(s)

    for pos, items in groups.items():
        if not items:
            continue
        total = sum(x["row_h"] for x in items)
        if pos == "bottom":
            # 先列出的离底边更远 -> 视觉上更靠上。
            # 微调加在各自 MargiV 上：正数上移（距底更远），负数下移。
            acc = margin_v
            for k in range(len(items) - 1, -1, -1):
                items[k]["margin_v"] = max(0, acc + items[k]["offset"])
                acc += items[k]["row_h"]
        elif pos == "center":
            # 居中用「顶对齐 + 计算出的 MarginV」实现，这样微调才有地方加
            acc = max(0, int((height - total) / 2))
            for it in items:
                it["margin_v"] = max(0, acc - it["offset"])
                acc += it["row_h"]
        else:  # top
            acc = margin_v
            for it in items:
                it["margin_v"] = max(0, acc - it["offset"])
                acc += it["row_h"]

    align = {"top": 8, "center": 8, "bottom": 2}
    style_lines = [
        ASS_STYLE_LINE.format(
            name=s["style_name"], font=s["font"], size=s["size"], color=s["color"],
            outline_color=s["outline_color"],
            bold=s["bold"], outline=s["outline"], shadow=s["shadow"],
            align=align.get(s["position"], 2), margin_v=s["margin_v"],
        )
        for s in specs
    ]
    if not style_lines:
        # 全被关掉时也要给 libass 一个合法样式，免得整份 ASS 被判为损坏
        style_lines = [ASS_STYLE_LINE.format(
            name="Default", font=font, size=base, color="&H00FFFFFF&",
            outline_color="&H00000000&", bold=0, outline=outline,
            shadow=shadow, align=2, margin_v=margin_v)]

    head = ASS_TRACKS_HEADER.format(w=width, h=height, styles="\n".join(style_lines))

    events: List[str] = []
    for s in specs:
        for cs, ce, txt in s["cues"]:
            body = esc(txt).replace("\n", "\\N")
            events.append(
                f"Dialogue: 0,{fmt_ass_ts(cs)},{fmt_ass_ts(ce)},"
                f"{s['style_name']},,0,0,0,,{body}"
            )
    return head + "\n".join(events) + "\n"


# ---------------------------------------------------------------------- LRC

def to_lrc(cues: Sequence[Cue], *, offset_ms: int = 0) -> str:
    out = []
    for c in cues:
        ms = int(c.start * 1000) + offset_ms
        ms = max(0, ms)
        m, rem = divmod(ms, 60_000)
        s, cs = divmod(rem, 1000)
        tag = f"{m:02d}:{s:02d}.{cs // 10:02d}"
        out.append(f"[{tag}]{' '.join(c.lines)}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------- TXT

def to_txt(cues: Sequence[Cue], *, with_ts: bool = False, paragraphs: bool = True) -> str:
    bilingual = any(c.trans_lines for c in cues)

    if with_ts:
        out = []
        for c in cues:
            ts = fmt_ts(c.start, sep=".")[:8]
            out.append(f"[{ts}] {' '.join(c.lines)}")
            if c.trans_lines:
                out.append(f"[{ts}] {' '.join(c.trans_lines)}")
        return "\n".join(out)

    if not paragraphs:
        out = []
        for c in cues:
            out.append(" ".join(c.lines))
            if c.trans_lines:
                out.append(" ".join(c.trans_lines))
        return "\n".join(out) + "\n"

    # 段落模式：句末标点结尾且停顿较久才换段，便于阅读
    paras: List[str] = []
    buf = ""
    tbuf = ""
    prev_end = None
    for c in cues:
        seg = " ".join(c.lines).strip()
        tseg = " ".join(c.trans_lines).strip() if c.trans_lines else ""
        if not seg and not tseg:
            continue
        if buf and prev_end is not None and (c.start - prev_end) > 1.5:
            paras.append(buf if not tbuf else buf + "\n" + tbuf)
            buf, tbuf = "", ""
        buf = (buf + seg) if buf else seg
        if tseg:
            tbuf = (tbuf + " " + tseg) if tbuf else tseg
        prev_end = c.end
        if seg[-1:] in "。！？!?…":
            paras.append(buf if not tbuf else buf + "\n" + tbuf)
            buf, tbuf = "", ""
    if buf or tbuf:
        paras.append(buf if not tbuf else buf + "\n" + tbuf)
    return "\n\n".join(p for p in paras if p.strip()) + "\n"


# ---------------------------------------------------------------- 派发

WRITERS = {
    "srt": lambda cues, **kw: to_srt(cues, sep=","),
    "vtt": lambda cues, **kw: to_vtt(cues),
    "ass": lambda cues, **kw: to_ass(cues, **kw),
    "lrc": lambda cues, **kw: to_lrc(cues),
    "txt": lambda cues, **kw: to_txt(cues),
    "sami": lambda cues, **kw: to_srt(cues, sep=","),  # 兼容占位
}


def write_subtitle(path: str, cues: Sequence[Cue], fmt: str | None = None, **kw) -> str:
    """写出字幕文件，返回实际路径。fmt 缺省时从扩展名推断。"""
    fmt = (fmt or os.path.splitext(path)[1].lstrip(".") or "srt").lower()
    if fmt not in WRITERS:
        raise ValueError(f"不支持的字幕格式：{fmt}（可选 {', '.join(sorted(WRITERS))}）")
    content = WRITERS[fmt](cues, **kw)
    # 字幕统一用 UTF-8：VTT/ASS 现代播放器都正常，SRT 建议加 BOM 兼容老播放器
    encoding = "utf-8-sig" if fmt == "srt" else "utf-8"
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding=encoding, newline="\n") as f:
        f.write(content)
    return path
