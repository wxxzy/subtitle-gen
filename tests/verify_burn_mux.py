"""验证成片「烧录字幕」与「多轨封装」逻辑。

覆盖：
  - pick_burn_variant：双语优先；没有 .bilingual 变体时由源/译单语现场
    合成双语（旧逻辑只有译文 → 烧出来「只有中文」）
  - bilingual_variant / build_mux_tracks：软字幕默认第一条「中英双语」轨，
    后面跟中文 / English 单语轨；未翻译时单轨按实际语种标语言
  - variant_label：双语 / 中文 / 原文
  - prepare_burn_ass：PlayRes=视频分辨率、auto_fontsize 推算、字号缩放、双语内联小字
  - srt_force_style：SRT 走 libass 默认 384×288 画布时的字号换算（不再巨大）
  - FFmpeg.burn 真实渲染：SRT / ASS 烧出的字形像素高度都在合理区间
  - run_one 端到端（假识别/假翻译 + 真 ffmpeg）：烧录中英双语、软字幕三条轨
    （und 双语 default=1 / eng / chi）、MKV 流顺序 video→audio→subtitle
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

FAILS: list[str] = []


def chk(name: str, cond, detail: str = ""):
    ok = bool(cond)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    if not ok:
        FAILS.append(name)


def banner(t: str):
    print("\n" + "=" * 64)
    print(t)
    print("=" * 64)


def make_cues():
    from subgen.segmenter import Cue
    src = [Cue(start=0.0, end=1.0, lines=["Hello there"])]
    trans = [Cue(start=0.0, end=1.0, lines=["你好，世界"])]
    req = [Cue(start=0.0, end=1.0, lines=["Hello there"],
               trans_lines=["你好，世界"])]
    return src, trans, req


def style_fontsize(ass_text: str) -> int:
    m = re.search(r"^Style: Default,[^,]*,[^,]*,", ass_text, re.M)
    if not m:
        # 兜住格式：Default,Font,size,
        m = re.search(r"^Style: Default,[^,]+,(\d+),", ass_text, re.M)
        return int(m.group(1)) if m else -1
    part = ass_text[m.start():].split(",", 3)
    return int(part[2])


def style_margin_v(ass_text: str) -> int:
    """取 Default 样式的 MarginV（字段索引 21）。"""
    line = next(l for l in ass_text.splitlines() if l.startswith("Style: Default"))
    return int(line.split(",")[21])


def test_pick_burn_variant():
    banner("[1] pick_burn_variant · 烧录用哪一份字幕")
    from subgen.segmenter import Cue
    from subgen.tasks import bilingual_variant, pick_burn_variant, variant_label
    src, trans, req = make_cues()

    variants = [(".en", src, "en"), (".zh", trans, "zh")]
    v = pick_burn_variant(variants)
    chk("无 .bilingual 变体 -> 现场合成双语（不是只烧译文）",
        v[0] == ".en-zh.bilingual", str(v[0]))
    chk("合成双语条数与时间轴跟原文一致",
        len(v[1]) == 1 and v[1][0].lines == ["Hello there"]
        and v[1][0].trans_lines == ["你好，世界"]
        and v[1][0].start == 0.0 and v[1][0].end == 1.0,
        str(v[1]))
    chk("合成双语标签是双语", variant_label(v) == "双语", variant_label(v))

    bi = bilingual_variant(variants)
    chk("bilingual_variant 返回同一结构", bi is not None and bi[0] == v[0])

    variants_bi = [(".en", src, "en"), (".zh", trans, "zh"),
                   (".en-zh.bilingual", req, "")]
    v = pick_burn_variant(variants_bi)
    chk("有现成双语 -> 直接用双语变体（不重复合成）",
        v is variants_bi[2] and v[0].endswith(".bilingual"), str(v[0]))
    chk("双语标签是双语", variant_label(v) == "双语", variant_label(v))

    v = pick_burn_variant([(".en-zh.bilingual", req, "")])
    chk("bilingual_only -> 选双语", v[0].endswith(".bilingual"), str(v[0]))

    v = pick_burn_variant([(".zh", trans, "zh")])
    chk("only_translated -> 选译文", v[0] == ".zh", str(v[0]))
    chk("单语译文标签是中文", variant_label(v) == "中文", variant_label(v))

    v = pick_burn_variant([("", src, "")])
    chk("未翻译 -> 只有原文那份", v[0] == "" and v[1] is src, str(v[0]))
    chk("未翻译标签是原文", variant_label(v) == "原文", variant_label(v))
    chk("空 variants 不崩", pick_burn_variant([])[0] == "")

    # 源/译条数对不上（异常数据）时不能强行配对，退回译文
    en2 = [Cue(start=0.0, end=0.5, lines=["A"]), Cue(start=0.5, end=1.0, lines=["B"])]
    zh1 = [Cue(start=0.0, end=1.0, lines=["甲乙"])]
    chk("源/译条数不一致 -> bilingual_variant 返回 None",
        bilingual_variant([(".en", en2, "en"), (".zh", zh1, "zh")]) is None)
    chk("条数不一致时烧录退回译文 .zh",
        pick_burn_variant([(".en", en2, "en"), (".zh", zh1, "zh")])[0] == ".zh")


def test_build_mux_tracks():
    banner("[1b] build_mux_tracks · 软字幕轨（默认中英双语 + 单语）")
    from subgen.tasks import build_mux_tracks
    src, trans, req = make_cues()
    d = tempfile.mkdtemp(prefix="subgen_test_mux_")
    try:
        en_srt = os.path.join(d, "L.en.srt")
        zh_srt = os.path.join(d, "L.zh.srt")
        with open(en_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:01,000\nHello there\n")
        with open(zh_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:01,000\n你好，世界\n")
        mono = [(en_srt, "en"), (zh_srt, "zh")]

        tracks = build_mux_tracks([(".en", src, "en"), (".zh", trans, "zh")],
                                  mono, "Lesson10 (1):坏/名")
        chk("有翻译 -> 共 3 条轨（双语 + 原文 + 译文）", len(tracks) == 3,
            str(tracks))
        if len(tracks) == 3:
            chk("第 1 条是双语轨", tracks[0][1] == "und" and tracks[0][2] == "中英双语",
                str(tracks[0]))
            chk("后面依次是 en / zh 单语轨",
                tracks[1][1] == "en" and tracks[2][1] == "zh",
                str([t[1] for t in tracks]))
            p = tracks[0][0]
            chk("双语轨是临时 SRT 且文件名已清洗",
                os.path.isfile(p) and os.path.basename(p).startswith("subgen_mux_bi_Lesson10"),
                p)
            with open(p, encoding="utf-8") as f:
                txt = f.read()
            chk("双语 SRT 同时含原文与译文（原文在上译文在下）",
                "Hello there\n你好，世界" in txt, txt[:200])
            chk("双语轨用 und 语言码 + 自定义标题",
                tracks[0][1] == "und" and len(tracks[0]) >= 3)

        # 未翻译：单轨按实际语种
        t2 = build_mux_tracks([("", src, "")], [], "L",
                              src_lang_code="", detected_lang="en")
        chk("未翻译无单语轨 -> 兜底 1 条 eng 轨",
            len(t2) == 1 and t2[0][1] == "en", str(t2))
        t3 = build_mux_tracks([("", src, "")], mono[:1], "L",
                              src_lang_code="", detected_lang="en")
        chk("未翻译有单语轨 -> 不合成双语，只 1 条轨",
            len(t3) == 1 and t3[0][1] == "en", str(t3))

        # 只翻译不保留原文
        t4 = build_mux_tracks([(".zh", trans, "zh")], mono[1:], "L",
                              detected_lang="en")
        chk("only_translated -> 无双语轨，仅 zh 轨",
            len(t4) == 1 and t4[0][1] == "zh", str(t4))

        # 只导出双语（无单语 SRT 轨）
        t5 = build_mux_tracks([(".en-zh.bilingual", req, "")], [], "L")
        chk("只有双语变体 -> 1 条 und 双语轨",
            len(t5) == 1 and t5[0][1] == "und" and t5[0][2] == "中英双语",
            str(t5))
        with open(t5[0][0], encoding="utf-8") as f:
            txt5 = f.read()
        chk("兜底双语 SRT 也含两种语言", "Hello there" in txt5 and "你好，世界" in txt5,
            txt5[:120])
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_prepare_burn_ass():
    banner("[2] prepare_burn_ass · PlayRes / 字号 / 双语小字")
    from subgen.formats import auto_fontsize, ui_scale
    from subgen.tasks import prepare_burn_ass
    src, trans, req = make_cues()

    p = prepare_burn_ass((".zh", trans, "zh"), "Lesson10",
                         width=720, height=1280, font="Microsoft YaHei")
    with open(p, encoding="utf-8") as f:
        ass = f.read()
    chk("生成临时 .ass 文件", os.path.isfile(p) and p.lower().endswith(".ass"), p)
    chk("PlayRes 是视频分辨率", "PlayResX: 720" in ass and "PlayResY: 1280" in ass)
    chk("字号按竖屏自动推算（auto_fontsize）",
        style_fontsize(ass) == auto_fontsize(720, 1280),
        f"{style_fontsize(ass)} vs {auto_fontsize(720, 1280)}")
    chk("竖屏字号受宽度约束（不超屏宽）",
        style_fontsize(ass) * 20 <= 720 * 0.84 + 1, str(style_fontsize(ass)))
    chk("字体透传", "Microsoft YaHei" in ass)
    chk("字幕文本是译文", "你好，世界" in ass and "Hello there" not in ass)
    from subgen.formats import auto_margin_v, AUTO_MARGIN_V_RATIO
    chk("自动底部边距 = 画面高度 17%（避开播放器进度条）",
        AUTO_MARGIN_V_RATIO == 0.17
        and style_margin_v(ass) == auto_margin_v(1280) == 218,
        str(style_margin_v(ass)))

    p2 = prepare_burn_ass((".zh", trans, "zh"), "Lesson10",
                          width=720, height=1280, fontsize=30)
    with open(p2, encoding="utf-8") as f:
        ass2 = f.read()
    chk("显式字号按 1080p 等效放大",
        style_fontsize(ass2) == int(round(30 * ui_scale(1280))),
        f"{style_fontsize(ass2)} vs {round(30 * ui_scale(1280))}")

    p3 = prepare_burn_ass((".en-zh.bilingual", req, ""), 'L3 (1):坏/名',
                          width=1920, height=1080)
    with open(p3, encoding="utf-8") as f:
        ass3 = f.read()
    chk("横屏 1080p 自动字号 = height*0.05",
        style_fontsize(ass3) == auto_fontsize(1920, 1080) == 54,
        str(style_fontsize(ass3)))
    chk("1080p 自动底部边距 = 184（17%）",
        style_margin_v(ass3) == auto_margin_v(1080) == 184,
        str(style_margin_v(ass3)))
    chk("双语：原文与译文都在", "Hello there" in ass3 and "你好，世界" in ass3)
    m = re.search(r"\\fs(\d+)", ass3)
    chk("双语：译文用更小字号", bool(m) and int(m.group(1)) < style_fontsize(ass3),
        str(m.group(1) if m else None))
    chk("文件名非法字符已清洗", os.path.basename(p3).startswith("subgen_burn_L3"),
        os.path.basename(p3))


def test_srt_force_style():
    banner("[3] srt_force_style · SRT 走默认画布时的字号换算")
    from subgen.audio import srt_force_style
    from subgen.formats import auto_fontsize, auto_margin_v

    st = srt_force_style("Microsoft YaHei", 720, 1280)
    kv = dict(x.split("=", 1) for x in st.split(",") if "=" in x)
    chk("含 FontName", kv.get("FontName") == "Microsoft YaHei", st)
    chk("含 Alignment=2 与 Outline/Shadow/MarginV",
        kv.get("Alignment") == "2" and "Outline" in kv and "Shadow" in kv
        and "MarginV" in kv, st)
    fs = int(kv["FontSize"])
    px = fs * 1280 / 288.0
    want = auto_fontsize(720, 1280)
    chk("720×1280 换算后渲染字号接近 auto_fontsize(30)",
        abs(px - want) <= 3, f"fs={fs} -> {px:.1f}px vs {want}")
    chk("远小于旧写死 FontSize=20 的 ≈89px", px < 40, f"{px:.1f}")
    mv_px = int(kv["MarginV"]) * 1280 / 288.0
    want_mv = auto_margin_v(1280)
    chk("720×1280 MarginV 换算后≈218px（画面高度 17%）",
        abs(mv_px - want_mv) <= 4, f"MarginV={kv['MarginV']} -> {mv_px:.1f}px vs {want_mv}")

    for (w, h) in ((1920, 1080), (3840, 2160), (4320, 7680)):
        kv = dict(x.split("=", 1) for x in srt_force_style("", w, h).split(",") if "=" in x)
        chk(f"{w}×{h} 无字体时不含 FontName", "FontName" not in kv, str(kv))
        fs = int(kv["FontSize"])
        px = fs * h / 288.0
        want = auto_fontsize(w, h)
        chk(f"{w}×{h} 渲染字号≈{want}px", abs(px - want) <= max(3, want * 0.06),
            f"fs={fs} -> {px:.1f}px")


def _mk_video(path: str, ffmpeg: str, *, with_audio: bool = False,
              audio_first: bool = False,
              w: int = 720, h: int = 1280, dur: float = 0.6):
    """生成测试视频。audio_first=True 时音轨排在视频前（模拟某些源 MP4）。"""
    if with_audio and audio_first:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
               "-f", "lavfi", "-i", f"color=c=gray:s={w}x{h}:d={dur}:r=10",
               "-map", "0:a", "-map", "1:v",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
               "-shortest", path]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        return r.returncode == 0 and os.path.isfile(path)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"color=c=gray:s={w}x{h}:d={dur}:r=10"]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if with_audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [path]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode == 0 and os.path.isfile(path)


def _frame_bbox(ffmpeg: str, video: str, png: str, ss: float = 0.2):
    """抽一帧，返回画面里白色字幕像素的 (x, y, w, h)；没有返回 None。"""
    from PIL import Image
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-ss", str(ss), "-i", video, "-frames:v", "1", png],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.isfile(png):
        return None
    im = Image.open(png).convert("L")
    w, h = im.size
    px = im.load()
    xs, ys = [], []
    for y in range(h):
        for x in range(w):
            if px[x, y] > 200:
                xs.append(x)
                ys.append(y)
    if not ys:
        return None
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def test_real_burn_render():
    banner("[4] FFmpeg.burn 真实渲染 · SRT / ASS 字形高度")
    from subgen.audio import FFmpeg
    from subgen.tasks import prepare_burn_ass
    import shutil
    ff = FFmpeg()
    if not ff.ffmpeg or not os.path.isfile(ff.ffmpeg):
        print("  SKIP  未找到 ffmpeg")
        return
    d = tempfile.mkdtemp(prefix="subgen_test_burn_")
    try:
        v = os.path.join(d, "in.mp4")
        if not _mk_video(v, ff.ffmpeg):
            print("  SKIP  生成测试视频失败")
            return
        srt = os.path.join(d, "a.srt")
        with open(srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:01,000\nHello world\n")
        out1 = os.path.join(d, "srt.mp4")
        ff.burn(v, srt, out1, font="Microsoft YaHei", encoder="x264")
        chk("SRT 烧录成功", os.path.isfile(out1) and os.path.getsize(out1) > 0)
        bb = _frame_bbox(ff.ffmpeg, out1, os.path.join(d, "srt.png"))
        chk("SRT 烧录画面有字幕", bb is not None, str(bb))
        if bb:
            chk("SRT 字形高度合理（旧版 54px → 新版约 19px）",
                12 <= bb[3] <= 28, f"bbox={bb}")
            chk("SRT 行宽不撑屏（< 一半屏宽）", bb[2] < 360, f"bbox={bb}")
            chk("SRT 字幕底部高于画面 88%（避开进度条）",
                bb[1] + bb[3] <= 1280 * 0.85, f"bbox={bb}")

        _, trans, _ = make_cues()
        ass = prepare_burn_ass((".zh", trans, "zh"), "t",
                               width=720, height=1280)
        out2 = os.path.join(d, "ass.mp4")
        ff.burn(v, ass, out2, font="Microsoft YaHei", encoder="x264")
        chk("ASS 烧录成功", os.path.isfile(out2) and os.path.getsize(out2) > 0)
        bb2 = _frame_bbox(ff.ffmpeg, out2, os.path.join(d, "ass.png"))
        chk("ASS 烧录画面有中文字幕", bb2 is not None, str(bb2))
        if bb2:
            chk("ASS 字形高度合理（约 22px）", 12 <= bb2[3] <= 34, f"bbox={bb2}")
            chk("ASS 行宽适中", 60 <= bb2[2] <= 360, f"bbox={bb2}")
            chk("ASS 字幕底部高于画面 88%（避开进度条）",
                bb2[1] + bb2[3] <= 1280 * 0.85, f"bbox={bb2}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _ffprobe_streams(ffprobe: str, path: str):
    r = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json",
         "-show_streams", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return []
    try:
        return json.loads(r.stdout).get("streams", [])
    except Exception:
        return []


def _extract_sub(ffmpeg: str, path: str, idx: int) -> str:
    """把第 idx 条字幕轨抽成 SRT 文本，失败返回空串。"""
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path,
         "-map", f"0:s:{idx}", "-f", "srt", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def test_run_one_e2e():
    banner("[5] run_one 端到端 · 默认中英双语烧录 / 三轨软字幕 / 流顺序")
    from subgen.audio import FFmpeg
    from subgen.engine import TranscribeResult
    from subgen.segmenter import Token
    from subgen.tasks import RunOptions, run_one
    import subgen.tasks as T
    import shutil

    ff = FFmpeg()
    if not ff.ffmpeg or not os.path.isfile(ff.ffmpeg):
        print("  SKIP  未找到 ffmpeg")
        return
    d = tempfile.mkdtemp(prefix="subgen_test_e2e_")
    try:
        # 场景 A 刻意用「音轨排在视频前」的源文件，验证封装后流顺序被纠正
        v = os.path.join(d, "lesson.mp4")
        if not _mk_video(v, ff.ffmpeg, with_audio=True, audio_first=True, dur=1.2):
            print("  SKIP  生成测试视频失败")
            return
        src_types = [s.get("codec_type") for s in _ffprobe_streams(ff.ffprobe, v)]
        chk("A 源文件：音轨确实排在第 0 流（模拟真实素材）",
            src_types[:2] == ["audio", "video"], str(src_types))

        class FakeT:
            _model = True
            verbose = False

            def __init__(self, lang="en"):
                self.lang = lang

            def transcribe(self, tmp, on_progress=None, total_duration=0):
                if on_progress:
                    on_progress(1.0, 1.0)
                toks = [
                    Token(text="Hello", start=0.0, end=0.35),
                    Token(text="there", start=0.36, end=0.7),
                    Token(text="my", start=0.75, end=0.95),
                    Token(text="friend", start=0.96, end=1.15),
                ]
                return TranscribeResult(
                    tokens=toks, language=self.lang,
                    duration=float(total_duration or 1.2), elapsed=0.1,
                    device="cpu", compute_type="int8")

        class FakeTr:
            verbose = False

            def __init__(self):
                self.opts = SimpleNamespace(src="")

            def translate(self, texts):
                return ["你好，朋友" for _ in texts]

        seen = []
        orig = T.prepare_burn_ass

        def wrap(variant, base_name, **kw):
            p = orig(variant, base_name, **kw)
            seen.append((variant[0], p))
            return p

        T.prepare_burn_ass = wrap
        try:
            # --- 场景 A：翻译成中文 + 不开双语 + burn + mux ---
            # 用户反馈「hardburn 只有中文」：不开 sBi 也应默认烧出中英双语
            out_a = os.path.join(d, "out_a")
            opts = RunOptions(
                inputs=[v], output=out_a, formats=["srt"],
                language="en", src_lang="en", translate="zh",
                burn=True, mux=True, model="turbo")
            res = run_one(v, opts, transcriber=FakeT("en"),
                          translator=FakeTr(), quiet=True)
            chk("A: 任务成功", res.ok, res.error)
            chk("A: 未开双语也烧「现场合成的双语」变体",
                bool(seen) and seen[-1][0] == ".en-zh.bilingual",
                str([s[0] for s in seen]))
            if seen:
                with open(seen[-1][1], encoding="utf-8") as f:
                    ass = f.read()
                chk("A: 烧录 ASS 同时含英文原文与中文译文（译文小号）",
                    "Hello" in ass and "你好" in ass
                    and re.search(r"\\fs\d+", ass) is not None, ass[:200])
            chk("A: hardburn.mp4 已生成",
                bool(res.burned) and os.path.isfile(res.burned), res.burned)
            chk("A: softsub.mkv 已生成",
                bool(res.muxed) and os.path.isfile(res.muxed), res.muxed)
            bb = _frame_bbox(ff.ffmpeg, res.burned, os.path.join(d, "a.png"))
            chk("A: 画面双语两行字幕（比单行高）且不撑屏",
                bb is not None and 30 <= bb[3] <= 110 and bb[2] < 420, str(bb))

            streams = _ffprobe_streams(ff.ffprobe, res.muxed)
            types = [s.get("codec_type") for s in streams]
            chk("A: MKV 流顺序统一为 video -> audio -> subtitle",
                types[:2] == ["video", "audio"]
                and all(t == "subtitle" for t in types[2:]), str(types))
            subs = [s for s in streams if s.get("codec_type") == "subtitle"]
            chk("A: 软字幕共 3 条轨（默认双语 + 单语）", len(subs) == 3,
                str([(s.get("tags", {}).get("language")) for s in subs]))
            if len(subs) == 3:
                chk("A: 第 1 条是 und 中英双语且设为默认",
                    subs[0].get("tags", {}).get("language") in (None, "und")
                    and subs[0].get("tags", {}).get("title") == "中英双语"
                    and subs[0].get("disposition", {}).get("default") == 1
                    and subs[1].get("disposition", {}).get("default") == 0
                    and subs[2].get("disposition", {}).get("default") == 0,
                    str([(s.get("tags", {}).get("language"),
                          s.get("tags", {}).get("title"),
                          s.get("disposition", {}).get("default")) for s in subs]))
                chk("A: 后两条单语轨是 eng / chi，标题 English / 中文",
                    [s.get("tags", {}).get("language") for s in subs[1:]] == ["eng", "chi"]
                    and [s.get("tags", {}).get("title") for s in subs[1:]]
                    == ["English", "中文"],
                    str([(s.get("tags", {}).get("language"),
                          s.get("tags", {}).get("title")) for s in subs[1:]]))
                t_bi = _extract_sub(ff.ffmpeg, res.muxed, 0)
                chk("A: 第 1 条轨内容同时有英文与中文（打开即可见双语）",
                    "Hello" in t_bi and "你好" in t_bi, t_bi[:160])
                t_en = _extract_sub(ff.ffmpeg, res.muxed, 1)
                t_zh = _extract_sub(ff.ffmpeg, res.muxed, 2)
                chk("A: 第 2/3 条轨分别是纯英文 / 纯中文",
                    "Hello" in t_en and "你好" not in t_en
                    and "你好" in t_zh and "Hello" not in t_zh,
                    f"en={t_en[:60]!r} zh={t_zh[:60]!r}")

            # --- 场景 B：开双语 -> 烧双语 ---
            seen.clear()
            out_b = os.path.join(d, "out_b")
            opts_b = RunOptions(
                inputs=[v], output=out_b, formats=["srt"],
                language="en", src_lang="en", translate="zh",
                bilingual=True, burn=True, mux=True, model="turbo")
            res_b = run_one(v, opts_b, transcriber=FakeT("en"),
                            translator=FakeTr(), quiet=True)
            chk("B: 双语任务成功", res_b.ok, res_b.error)
            chk("B: 烧录用的是双语变体",
                bool(seen) and seen[-1][0].endswith(".bilingual"),
                str([s[0] for s in seen]))
            if seen:
                with open(seen[-1][1], encoding="utf-8") as f:
                    ass_b = f.read()
                chk("B: 双语 ASS 同时含英文与中文，译文小字",
                    "Hello" in ass_b and "你好" in ass_b
                    and re.search(r"\\fs\d+", ass_b) is not None)
                chk("B: 双语 ASS 的译文比原文小",
                    int(re.search(r"\\fs(\d+)", ass_b).group(1)) < style_fontsize(ass_b))
            chk("B: 双语 SRT 已导出",
                any(p.endswith(".bilingual.srt") for p in res_b.outputs),
                str(res_b.outputs))
            subs_b = [s for s in _ffprobe_streams(ff.ffprobe, res_b.muxed)
                      if s.get("codec_type") == "subtitle"]
            chk("B: 软字幕仍为 3 条轨，默认轨 und 双语（不重复生成两条双语）",
                len(subs_b) == 3
                and subs_b[0].get("tags", {}).get("language") in (None, "und")
                and subs_b[0].get("tags", {}).get("title") == "中英双语"
                and subs_b[0].get("disposition", {}).get("default") == 1,
                str([(s.get("tags", {}).get("language"),
                      s.get("tags", {}).get("title"),
                      s.get("disposition", {}).get("default")) for s in subs_b]))

            # --- 场景 C：不翻译，只封装软字幕 -> 语言标签按实际识别语种，不再是 und ---
            out_c = os.path.join(d, "out_c")
            opts_c = RunOptions(
                inputs=[v], output=out_c, formats=["srt"],
                language="en", burn=False, mux=True, model="turbo")
            res_c = run_one(v, opts_c, transcriber=FakeT("en"),
                            translator=None, quiet=True)
            chk("C: 任务成功", res_c.ok, res_c.error)
            chk("C: 未开启烧录就不生成 hardburn",
                not res_c.burned, res_c.burned)
            subs_c = [s for s in _ffprobe_streams(ff.ffprobe, res_c.muxed)
                      if s.get("codec_type") == "subtitle"]
            chk("C: 单轨软字幕语言标为 eng（不是 und）",
                len(subs_c) == 1
                and subs_c[0].get("tags", {}).get("language") == "eng"
                and subs_c[0].get("tags", {}).get("title") == "English",
                str([(s.get("tags", {}).get("language"),
                      s.get("tags", {}).get("title")) for s in subs_c]))
            chk("C: 单轨默认 disposition=default",
                bool(subs_c) and subs_c[0].get("disposition", {}).get("default") == 1)
            types_c = [s.get("codec_type")
                       for s in _ffprobe_streams(ff.ffprobe, res_c.muxed)]
            chk("C: 未翻译的 MKV 流顺序也是 video -> audio -> subtitle",
                types_c[:2] == ["video", "audio"]
                and types_c[2:] == ["subtitle"], str(types_c))
        finally:
            T.prepare_burn_ass = orig
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    test_pick_burn_variant()
    test_build_mux_tracks()
    test_prepare_burn_ass()
    test_srt_force_style()
    test_real_burn_render()
    test_run_one_e2e()
    print("\n" + "=" * 64)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        raise SystemExit(1)
    print("全部通过")
