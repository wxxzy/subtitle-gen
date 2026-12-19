"""任务编排层 —— CLI 与 GUI 共用的处理入口。

设计意图：早期 `process_one()` 把「参数解析、日志打印、进度显示」和
「实际处理」揉在一起，导致 GUI 无法复用。这里把实际处理抽出来，
对外只依赖一个 RunOptions（纯数据）和一个 Reporter（输出通道）。

    CLI  -> build_options(argparse.Namespace) -> run_one(...)
    GUI  -> build_options(dict from JS)       -> run_one(...)

两条路径走的是同一份逻辑，行为天然一致。
"""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .audio import FFmpeg, encoder_label, is_media_file, is_video
from .engine import TranscribeOptions, Transcriber
from .formats import write_subtitle
from .reporter import Cancelled, NullReporter, Reporter
from .segmenter import Cue, build_cues
from .translator import (
    TranslateOptions, lang_label, make_translator, norm_lang, translate_cues,
)


# 中文识别时喂给模型的简体引导语。
# Whisper 对中文常输出繁体（训练数据里繁体占比不低），加这句能明显减少繁体。
CN_PROMPT_HINT = "以下是简体中文普通话内容。"

# 中文语言代码（含粤语、繁体写法）
ZH_CODES = {"zh", "zh-cn", "zh-hans", "zh-tw", "zh-hant", "chs", "cht", "cn", "yue"}


def _is_chinese(lang: Optional[str]) -> bool:
    """判断目标语言是否是中文（用于决定要不要做简繁转换、加简体引导）。"""
    if not lang:
        return False
    return lang.strip().lower().replace("_", "-") in ZH_CODES


def _glossary_terms(glossary: str) -> List[str]:
    """从术语表里取出"原词"部分，用于构造识别提示词。

    术语表格式是 `原词=译词`（每行一条）。识别阶段只需要原词 ——
    把这些词喂给模型，它就知道"妙脆角"是个真词，不会听成"妙翠脚"。
    """
    out: List[str] = []
    for line in (glossary or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("=>", "=", "："):
            if sep in line:
                line = line.split(sep, 1)[0].strip()
                break
        if line and line not in out:
            out.append(line)
    return out


def _simplify(text: str) -> str:
    """繁体转简体。zhconv 缺失时原样返回（不因缺依赖而失败）。"""
    try:
        from zhconv import convert
    except ImportError:
        return text
    try:
        return convert(text, "zh-cn")
    except Exception:
        return text


def _apply_fixups(text: str, fixups: str) -> str:
    """按「错误词=正确词」替换表纠正识别结果。

    为什么要这个：同音字/方言词错误（如"妙翠脚"→"妙脆角"）光靠模型
    不一定能纠对，但人工一看就知道。配一张替换表，
    对**已生成的字幕**也能直接后处理，不用重新跑一遍 ASR。
    """
    if not text or not fixups:
        return text
    for line in fixups.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("=>", "=", "："):
            if sep in line:
                wrong, right = line.split(sep, 1)
                wrong, right = wrong.strip(), right.strip()
                if wrong and right and wrong != right:
                    text = text.replace(wrong, right)
                break
    return text


def build_asr_prompt(
    *,
    prompt: Optional[str] = None,
    glossary: str = "",
    language: Optional[str] = None,
) -> Optional[str]:
    """组装喂给 ASR 的提示词（CLI 与 GUI 共用）。

    三部分：
      1. 用户手填的提示词（人名、专业术语）
      2. **术语表里的原词** —— 早期只把术语表喂给翻译，等于"识别错了再靠
         翻译纠正"，但错别字会污染译文。在识别源头就告诉模型正确写法才对。
      3. 简体引导（中文时），能明显减少繁体输出。

    实测（方言短剧）：加提示词后 large 模型的术语错误从 6 处降到 0 处。
    """
    parts: List[str] = []
    if prompt and prompt.strip():
        parts.append(prompt.strip())
    terms = _glossary_terms(glossary)
    if terms:
        parts.append("、".join(terms))
    # 只在**明确**是中文时加简体引导。
    # language 为空（自动检测）时不加 —— 否则英文素材会被塞进中文提示词，
    # 反而可能把模型带偏。（这是写测试时发现的边界问题）
    if _is_chinese(language):
        parts.append(CN_PROMPT_HINT)
    return "。".join(p for p in parts if p) or None


def load_rules(spec: Optional[str]) -> str:
    """读取纠错规则：可以是文件路径，也可以是内联规则字符串。"""
    if not spec:
        return ""
    s = spec.strip()
    if os.path.isfile(s):
        try:
            with open(s, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""
    return s


@dataclass
class RunOptions:
    """一次处理任务的全部参数。纯数据，不依赖 argparse 也不依赖 GUI。"""

    # 输入输出
    inputs: List[str] = field(default_factory=list)
    output: str = ""                    # 输出目录或文件名，空=与输入同目录
    formats: List[str] = field(default_factory=lambda: ["srt"])

    # ASR
    model: str = "turbo"
    device: str = "auto"
    compute_type: str = "auto"
    language: Optional[str] = None
    task: str = "transcribe"
    beam_size: int = 2
    prompt: Optional[str] = None
    vad: bool = True
    denoise: bool = False
    start: Optional[float] = None
    end: Optional[float] = None
    model_dir: str = ""
    # 识别结果后处理
    simplify: bool = True          # 繁体自动转简体（中文时生效）
    fixups: str = ""               # 纠错替换表，每行 "错误词=正确词"

    # 排版
    max_chars: int = 21
    max_lines: int = 2
    max_duration: float = 7.0
    min_duration: float = 1.0
    # 语义断句：用 LLM 按语义分句，失败自动降级到规则断句。
    # 需要配置 API Key（复用翻译的大模型配置）。
    semantic_breaks: bool = False

    # 翻译
    translate: Optional[str] = None     # 目标语言代码
    src_lang: Optional[str] = None
    bilingual: bool = False
    only_translated: bool = False
    bilingual_only: bool = False
    mt_backend: str = "auto"
    mt_glossary: str = ""
    mt_context: str = ""
    mt_batch: int = 32
    mt_model_dir: str = ""
    api_key: str = ""
    api_base: str = ""
    llm_model: str = "deepseek-chat"

    # 去除原字幕（硬字幕遮盖）
    desub: bool = False
    desub_region: str = ""        # x,y,w,h；空则自动检测
    desub_method: str = "blur"
    desub_only: bool = False      # 只出干净视频，不生成字幕

    # 视频输出
    burn: bool = False
    mux: bool = False
    font: str = "Microsoft YaHei"
    font_size: int = 0

    # 其它
    json_out: Optional[str] = None


@dataclass
class FileResult:
    input: str
    ok: bool = False
    error: str = ""
    duration: float = 0.0
    cues: int = 0
    language: str = ""
    elapsed: float = 0.0
    speed: float = 0.0
    device: str = ""
    outputs: List[str] = field(default_factory=list)
    burned: str = ""
    burn_encoder: str = ""   # 实际烧录用的编码器（nvenc / x264 / x265）
    muxed: str = ""
    cleaned: str = ""
    subtitle_preview: List[dict] = field(default_factory=list)


# ------------------------------------------------------------------ 工具

def line_width_for(max_chars: int, w: int, h: int) -> int:
    """按画面实际宽度决定每行能放多少半角字符。

    max_chars 是「汉字数」，竖屏视频屏宽有限，直接沿用会溢出。
    取用户设定与画面物理容量的较小值——画面优先。
    """
    user_w = max(6, max_chars) * 2
    if w <= 0:
        return user_w
    usable = w * 0.84
    fs = min(h * 0.045, usable / 20) if h > w else h * 0.05
    fs = max(14, fs)
    by_screen = int(usable / (fs * 0.5))
    return max(12, min(user_w, by_screen))


def outdir_of(path: str, src: str) -> str:
    """输出目录：空则用源文件目录；是目录就用它；是文件名就用其所在目录。"""
    if not path:
        return os.path.dirname(os.path.abspath(src))
    if os.path.splitext(path)[1]:
        return os.path.dirname(path) or "."
    return path


def build_preview_rows(variants, cues, src_lang_code: str = "",
                       tgt_code: str = "") -> List[dict]:
    """把导出的多个语种变体合并成「原文 + 译文」的预览行。

    默认会产出「源语言 + 目标语言」两份单语文件，早期直接取 variants[0]，
    多半是源语言文件 -> 主界面预览里译文永远空白，看起来就像只有一种语言。
    优先用双语变体；没有就把两份单语按同一时间轴一一配对（翻译是一一对应
    的，长度必然相同）；实在没有才退回单轨。
    """
    def is_bi(v):
        # 双语变体的后缀历史上用过 .zh-en.bilingual / .bilingual.srt 等，
        # 只要文件名里出现 bilingual 就当双语，避免命名差异导致预览丢译文。
        return "bilingual" in str(v[0] or "").lower()

    bi = next((v for v in variants if is_bi(v)), None)
    mono = [v for v in variants if v and v[1] and not is_bi(v)]
    src_v = next((v for v in mono if v[2] == src_lang_code), None)
    tgt_v = next((v for v in mono if v[2] == tgt_code), None)
    # 兜底：语言代码对不上（自动检测、代码别名、源/目标被误判成同一语种）时，
    # 按 variants 的固定构造顺序「源 -> 译」配对。只靠代码匹配会让预览回退到
    # variants[0]，看起来就只有一种语言 —— 这是用户反复反馈的痛点。
    if src_v is tgt_v:
        tgt_v = None          # 源/目标代码相同或都为空：不能自己跟自己配对
    if not (src_v and tgt_v):
        if len(mono) >= 2:
            src_v, tgt_v = mono[0], mono[1]
        elif not src_v and mono:
            src_v = mono[0]

    rows: List[dict] = []
    if bi is not None:
        for c in bi[1]:
            rows.append({
                "start": c.start, "end": c.end,
                "text": " ".join(c.lines),
                "trans": " ".join(c.trans_lines) if c.trans_lines else "",
            })
    elif src_v and tgt_v and len(src_v[1]) == len(tgt_v[1]):
        for a, b in zip(src_v[1], tgt_v[1]):
            rows.append({
                "start": a.start, "end": a.end,
                "text": " ".join(a.lines),
                "trans": " ".join(b.lines),
            })
    else:
        for c in (variants[0][1] if variants else cues):
            rows.append({
                "start": c.start, "end": c.end,
                "text": " ".join(c.lines),
                "trans": " ".join(c.trans_lines) if c.trans_lines else "",
            })
    return rows


def _is_bilingual_variant(v) -> bool:
    return "bilingual" in str((v[0] if v else "") or "").lower()


def _safe_stem(name: str) -> str:
    s = "".join("_" if ch in '<>:"/\\|?*' else ch for ch in str(name or ""))
    return s.strip(" .") or "sub"


def bilingual_variant(variants):
    """返回双语变体；没有现成的双语变体但源/译单语都齐时，现场合成一份。

    用户打开「烧录字幕」时只有译文会被烧进画面（英文字幕不见了），
    或者只烧了英文原文（旧 bug）——两边都不完整。英语学习类素材默认
    应该中英同屏：有 `.bilingual` 变体就用它，没有就按 variants 固定
    的「源在前、译在后」顺序把两份单语按时间轴一一配对合成双语 cue
    （translate_cues 保证两者条数、时间轴完全一致）。源/译条数对不上
    时返回 None，调用方退回单语逻辑。
    """
    if not variants:
        return None
    for v in variants:
        if _is_bilingual_variant(v):
            return v
    mono = [v for v in variants if v and v[1]]
    if len(mono) < 2:
        return None
    src_v, tgt_v = mono[0], mono[-1]
    if len(src_v[1]) != len(tgt_v[1]):
        return None
    both = []
    for a, b in zip(src_v[1], tgt_v[1]):
        c = Cue(start=a.start, end=a.end, tokens=list(getattr(a, "tokens", []) or []))
        c.lines = list(a.lines)
        c.trans_lines = list(b.lines)
        both.append(c)
    src_code = src_v[2] or "src"
    tgt_code = tgt_v[2] or "tgt"
    return (f".{src_code}-{tgt_code}.bilingual", both, "")


def pick_burn_variant(variants):
    """挑要烧进画面的那份字幕（返回 variants 里的那一项）。

    优先级：双语（含现场合成的）-> 译文 -> 原文。
    - 旧逻辑取 out_paths 第一个 .srt（源语言）→ 英文素材只烧了英文；
    - 只烧译文又会丢掉原文（用户反馈「只有中文一种字幕」）；
    - 所以只要有源+译两份就烧中英双语，只有译文（如 only_translated）
      或只有原文（未翻译/翻译失败）时才退回单语。
    """
    bi = bilingual_variant(variants)
    if bi is not None:
        return bi
    if not variants:
        return ("", [], "")
    usable = [v for v in variants if v and v[1]]
    return usable[-1] if usable else variants[-1]


def variant_label(v) -> str:
    """烧录/日志用的中文说明：双语 / 中文 / 原文…"""
    if not v:
        return "字幕"
    if _is_bilingual_variant(v):
        return "双语"
    lang = str(v[2] or "")
    if lang:
        return lang_label(lang) or lang
    return "原文"


def prepare_burn_ass(variant, base_name: str, *, width: int, height: int,
                     font: str = "Microsoft YaHei", fontsize: int = 0) -> str:
    """把要烧录的变体渲染成带样式的 ASS（PlayRes=视频分辨率），返回临时文件路径。

    为什么烧 ASS 而不是 SRT：
      - SRT 没有样式表，libass 套默认 384×288 画布。旧代码写死 FontSize=20，
        在 720×1280 竖屏上被放大到 ≈89（实测字形高 54px），一行英文几乎
        撑满屏宽，字大得离谱；
      - 生成 ASS 时 PlayRes 就是实际分辨率，to_ass() 的 auto_fontsize()
        按「屏高 4.5%、竖屏还受宽度约束」推算字号，描边/底边距同比例，
        和校对页预览同一套观感；双语时译文自动小一号（原文在上译文在下）。
    """
    suffix, vcues, _lang = variant
    safe = _safe_stem(f"{base_name}{suffix or ''}")
    path = os.path.join(tempfile.gettempdir(), f"subgen_burn_{safe}.ass")
    write_subtitle(path, vcues, "ass", width=width, height=height,
                   font=font, fontsize=fontsize)
    return path


def build_mux_tracks(variants, mux_tracks, base_name: str, *,
                     src_lang_code: str = "", detected_lang: str = "") -> list:
    """准备要封装进 MKV 的字幕轨：默认「中英双语」在第一条，随后各单语轨。

    为什么加双语轨：软字幕默认轨是观众打开文件后直接看到的那条。
    旧版只放单语轨且默认是英文（后改成中文），用户反馈「softsub 没有字幕」
    ——不少播放器只自动启用第一条/default 轨，或者用户不会手动切。把
    「中英双语」放第一条并设为默认，打开即有字幕且中英同屏；想只看某一种
    语言再切到后面的中文 / English 轨。

    没有翻译（只有原文）时不会加双语轨，退回单语轨并按实际语种标语言。
    """
    tracks = []
    bi = bilingual_variant(variants)
    if bi is not None:
        p = os.path.join(tempfile.gettempdir(),
                         f"subgen_mux_bi_{_safe_stem(base_name)}.srt")
        write_subtitle(p, bi[1], "srt")
        tracks.append((p, "und", "中英双语"))
    tracks.extend(mux_tracks)
    if not tracks:
        # 没有单语 SRT 轨（未翻译 / 非 srt 格式）：用要展示的那份兜底
        fb = pick_burn_variant(variants)
        p = os.path.join(tempfile.gettempdir(),
                         f"subgen_mux_{_safe_stem(base_name)}.srt")
        write_subtitle(p, fb[1], "srt")
        if _is_bilingual_variant(fb):
            tracks = [(p, "und", "中英双语")]
        else:
            lang = fb[2] or src_lang_code or detected_lang or "und"
            tracks = [(p, lang)]
    return tracks


# ------------------------------------------------------------------ 单文件

def run_one(
    src: str,
    opts: RunOptions,
    *,
    reporter: Optional[Reporter] = None,
    transcriber: Optional[Transcriber] = None,
    translator: Optional[object] = None,
    model_path: Optional[str] = None,
    quiet: bool = False,
) -> FileResult:
    """处理单个文件。CLI 和 GUI 都走这里。"""
    rep = reporter or NullReporter()
    ff = FFmpeg()
    res = FileResult(input=os.path.abspath(src))

    rep.check_cancel()

    if not os.path.isfile(src):
        res.error = "文件不存在"
        return res
    if not is_media_file(src):
        res.error = f"不支持的扩展名：{os.path.splitext(src)[1]}"
        return res
    if not ff.has_audio(src):
        res.error = "该文件没有音轨"
        return res

    dur = ff.duration(src)
    res.duration = round(dur, 2)

    clip = None
    if opts.start is not None or opts.end is not None:
        s = opts.start or 0.0
        e = opts.end if opts.end is not None else dur
        clip = (s, max(0.0, e - s))
        dur = clip[1]
        res.duration = round(dur, 2)

    tmp = None
    try:
        # 0) 去除原视频的硬字幕（可选）
        # 放在最前面：后续识别和导出都基于处理后的干净视频，
        # 这样烧录的新字幕不会叠在旧字幕上。
        work_src = src
        if opts.desub:
            from .desub import Region, detect_subtitle_region, default_output, remove_subtitles

            rep.stage("desub", "去除原字幕（遮盖）…")
            rep.check_cancel()

            regions: List[Region] = []
            if opts.desub_region:
                nums = [v.strip() for v in opts.desub_region.replace("，", ",").split(",")]
                if len(nums) == 4:
                    try:
                        regions = [Region(*(int(float(v)) for v in nums))]
                    except Exception:
                        regions = []
            if not regions:
                dr = detect_subtitle_region(src)
                if dr and dr.region:
                    regions = [dr.region]
                    rep.log(f"自动检测到字幕区 y={dr.region.y}（置信度 {dr.confidence:.2f}）")
                else:
                    rep.log(f"未检测到字幕，跳过去字幕：{dr.reason if dr else '未知'}")

            if regions:
                target = default_output(src, suffix=".clean")
                try:
                    remove_subtitles(src, target, regions, method=opts.desub_method)
                except Exception as e:
                    rep.log(f"去字幕失败（继续处理原视频）：{e}")
                else:
                    work_src = target
                    res.cleaned = os.path.abspath(target)
                    res.outputs.append(res.cleaned)
                    rep.log(f"已输出干净视频：{os.path.basename(target)}")

        # 只出干净视频
        if opts.desub_only and res.cleaned:
            res.ok = True
            rep.stage("done", "完成（仅输出去字幕视频）")
            return res

        # 1) 抽音轨
        rep.stage("audio", "抽取音轨（16 kHz 单声道）…", total=1.0)
        tmp = ff.extract_audio(
            src, sample_rate=16000, mono=True, denoise=opts.denoise,
            start=clip[0] if clip else None, duration=clip[1] if clip else None,
        )
        rep.update(1.0)
        rep.check_cancel()

        # 2) 识别
        rep.stage("asr", "语音识别中…", total=dur if dur > 0 else 1.0)

        # 组装识别提示词。术语表也参与识别、中文自动加简体引导，
        # 实测对专有名词和同音字改善明显（详见 build_asr_prompt 的说明）。
        # 注意：语言未指定时这里不加简体引导（怕带偏英文素材），
        # 但识别出结果后若确认是中文，会在下面补做繁简转换兜底。
        asr_prompt = build_asr_prompt(
            prompt=opts.prompt,
            glossary=opts.mt_glossary,
            language=opts.language,
        )

        # 别名（turbo/large…）必须解析成真实仓库名或本地目录，
        # 否则 faster-whisper 会当成 HF 仓库去联网找（踩过：触发了错误下载）
        from .models import resolve_model as _resolve
        topts = TranscribeOptions(
            model=_resolve(opts.model), device=opts.device, compute_type=opts.compute_type,
            language=opts.language, task=opts.task, beam_size=opts.beam_size,
            vad=opts.vad, initial_prompt=asr_prompt,
        )
        tr = transcriber or Transcriber(topts, verbose=False, model_path=model_path)
        # model_path 为空且模型不在项目缓存里时，主动确保下载到**项目目录**。
        # 否则 faster-whisper 会用自己的默认缓存（~/.cache/huggingface），
        # 出现"模型下到了别处、体积统计不到"的困惑（踩过）。
        if transcriber is None and not model_path and not os.path.isdir(topts.model):
            try:
                from .models import ensure_model as _ensure
                from .paths import app_dir as _app_dir
                cache = opts.model_dir or os.path.join(_app_dir(), "models")
                p = _ensure(topts.model, cache_dir=cache, verbose=False)
                tr = Transcriber(topts, verbose=False, model_path=p)
            except Exception as e:
                rep.log(f"模型准备失败：{e}")
        if transcriber is not None:
            tr.opts = topts

        # 显式先加载模型，并把耗时如实告知。
        # 关键：load() 要把权重读进显存，large 模型在机械盘上要几十秒到几分钟。
        # 早期版本 load 发生在 transcribe 内部，那段时间界面毫无输出，
        # 用户完全不知道是在干活还是卡死了 —— 必须显式加载并上报。
        if not getattr(tr, "_model", None):
            rep.stage("load", "正在加载识别模型（首次较慢，请稍候）…", total=1.0)
            t_load = time.time()
            rep.check_cancel()
            tr.load()
            rep.update(1.0, extra=f"耗时 {time.time() - t_load:.1f}s")
            if getattr(tr, "verbose", False):
                pass
        rep.stage("asr", "语音识别中…", total=dur if dur > 0 else 1.0)

        def on_prog(done: float, total: float) -> None:
            rep.check_cancel()
            rep.update(done)

        t_res = tr.transcribe(tmp, on_progress=on_prog, total_duration=dur)
        res.language = t_res.language
        res.elapsed = round(t_res.elapsed, 2)
        res.speed = round(t_res.speed, 2)
        res.device = t_res.device
        rep.update(dur, extra=f"{t_res.speed:.1f}x 实时")

        # 2.5) 识别结果后处理
        # 分两层做，各有原因：
        #   - 简繁转换：逐字映射，可以安全地在 **token 层**做，时间轴不受影响
        #   - 纠错替换：需要整句上下文（错词可能被切成多个 token），
        #     所以放到断句之后的 **cue 层**做
        # 用**实际识别出的语言**判断，不能用默认值兜底 ——
        # 否则英文素材也会被"繁转简"，虽然对英文无害但没意义且浪费。
        zh = _is_chinese(res.language) or _is_chinese(opts.language) or _is_chinese(opts.src_lang)
        if opts.simplify and zh:
            for tok in t_res.tokens:
                if tok.text:
                    tok.text = _simplify(tok.text)

        # 3) 断句
        frame_w, frame_h = ff.video_size(work_src) if is_video(work_src) else (1920, 1080)
        line_w = line_width_for(opts.max_chars, frame_w, frame_h)

        # 语义断句（可选）：LLM 按语义给出断点，时间轴完全来自原 token。
        # 每组单独跑规则断句 —— 只负责组内折行/时长，不会跨语义边界切。
        # LLM 失败时 groups=None，走原来的纯规则路径。
        groups = None
        if opts.semantic_breaks:
            from .resegment import semantic_groups
            groups = semantic_groups(
                t_res.tokens,
                api_key=opts.api_key, api_base=opts.api_base,
                model=opts.llm_model, verbose=not quiet,
            )
            if groups is None and not quiet:
                print("[断句] 语义断句不可用，使用规则断句")

        if groups:
            cues = []
            for g in groups:
                cues.extend(build_cues(
                    g, max_line_width=line_w, max_lines=opts.max_lines,
                    max_dur=opts.max_duration, min_dur=opts.min_duration,
                    no_split=True,   # 语义边界已定，规则只折行不切分
                ))
            # 语义分组后仍可能过短/重叠，统一后处理一次
            if cues:
                from .segmenter import _post_process
                cues = _post_process(
                    cues, min_dur=opts.min_duration, max_dur=opts.max_duration
                )
        else:
            cues = build_cues(
                t_res.tokens, max_line_width=line_w, max_lines=opts.max_lines,
                max_dur=opts.max_duration, min_dur=opts.min_duration,
            )
        if not cues:
            res.error = "未识别到任何语音内容（可能是纯音乐或静音）"
            return res
        res.cues = len(cues)

        # 纠错替换：在 cue 层做，因为错词可能被切成多个 token，
        # 只有拼成整句才能匹配上（如"妙 翠 脚"→"妙脆脚"）
        if opts.fixups:
            for c in cues:
                c.lines = [_apply_fixups(l, opts.fixups) for l in c.lines]

        if clip:
            for c in cues:
                c.start += clip[0]
                c.end += clip[0]

        # 4) 翻译
        src_lang_code = ""
        variants: List[tuple] = [("", cues, "")]
        if translator is not None and opts.translate:
            rep.check_cancel()
            tgt = norm_lang(opts.translate) or "en"
            # 源语言必须以「实际识别结果」为准。
            # 语言选「自动」时 opts.src_lang 是空的 —— 早期这里兜底成 zh，
            # 于是「译成中文」被误判成「源语言也是中文」，整片直接失败。
            real_src = norm_lang(opts.src_lang or t_res.language)
            src_lang = real_src or "zh"      # 仅用于文件名后缀，不参与判断
            src_lang_code = src_lang

            if real_src and real_src == tgt:
                # 素材语言 == 目标语言：没什么可翻的，跳过并说明，别让任务失败
                rep.log(f"识别语言是{lang_label(real_src)}，与目标语言相同，跳过翻译")
                rep.stage("export", "无需翻译，直接导出…")
            else:
                # prompt 里要用真实源语言（translator 是在识别之前初始化的，
                # 那时还不知道素材是什么语言）
                if real_src:
                    try:
                        translator.opts.src = real_src
                    except Exception:
                        pass
                rep.stage("translate", f"翻译 {lang_label(src_lang)} → {lang_label(tgt)}…")

                try:
                    tr_res = translate_cues(
                        cues, translator, target_lang=tgt,
                        max_line_width=line_w, max_lines=opts.max_lines,
                    )
                except Cancelled:
                    raise
                except Exception as e:
                    res.error = f"翻译失败：{type(e).__name__}: {e}"
                    # 翻译失败仍产出源语言字幕，不要整个任务白跑
                    variants = [("", cues, "")]
                else:
                    variants = []
                    if not opts.bilingual_only:
                        if not opts.only_translated:
                            variants.append((f".{src_lang}", tr_res["src"], src_lang))
                        variants.append((f".{tgt}", tr_res["trans"], tgt))
                    if opts.bilingual or opts.bilingual_only:
                        variants.append((f".{src_lang}-{tgt}.bilingual", tr_res["bilingual"], ""))
                    if not variants:
                        variants = [("", cues, "")]

        # 5) 导出
        rep.stage("export", "导出字幕文件…")
        base, _ext = os.path.splitext(src)
        out_paths: List[str] = []
        mux_tracks: List[tuple] = []

        for suffix, vcues, vlang in variants:
            for fmt in opts.formats:
                if opts.output and len(opts.formats) == 1 and len(variants) == 1 \
                        and os.path.splitext(opts.output)[1]:
                    out = opts.output
                else:
                    d = outdir_of(opts.output, src)
                    if d and not os.path.isdir(d):
                        os.makedirs(d, exist_ok=True)
                    out = os.path.join(d, f"{os.path.basename(base)}{suffix}.{fmt}")

                kw = {}
                if fmt == "ass":
                    kw = dict(width=frame_w, height=frame_h,
                              font=opts.font, fontsize=opts.font_size)
                write_subtitle(out, vcues, fmt, **kw)
                out_paths.append(os.path.abspath(out))
                if vlang and fmt == "srt":
                    mux_tracks.append((os.path.abspath(out), vlang))

        res.outputs = out_paths

        # 字幕预览（GUI 用；CLI 忽略）。多语种合并逻辑抽到 build_preview_rows，
        # 便于单独验证：预览里必须同时看得到原文和译文。
        preview_rows = build_preview_rows(
            variants, cues, src_lang_code, norm_lang(opts.translate) or "")
        for i, row in enumerate(preview_rows[:200], 1):
            res.subtitle_preview.append({
                "index": i,
                "start": round(row["start"], 3),
                "end": round(row["end"], 3),
                "text": row["text"],
                "trans": row["trans"],
            })

        vid_out_dir = outdir_of(opts.output, src) or os.path.dirname(os.path.abspath(src))
        if vid_out_dir and not os.path.isdir(vid_out_dir):
            os.makedirs(vid_out_dir, exist_ok=True)
        vid_base = os.path.join(vid_out_dir, os.path.basename(os.path.splitext(base)[0]))

        # 6) 烧录
        if opts.burn and is_video(src):
            rep.check_cancel()
            # 提前说明用 GPU 加速还是 CPU 软编：CPU 明显更慢，先讲清楚省得以为卡死。
            # 带上实际分辨率：H.264 + 8K 超 NVENC 单边上限 4096 时只能 CPU，别误报 GPU。
            try:
                _vw, _vh = ff.video_size(work_src)
                _plan = ff.plan_encoder(width=_vw, height=_vh)
            except Exception:
                _plan = {"encoder": "x264", "gpu": False}
            _burn_lbl = encoder_label(_plan.get("encoder", "")) or "CPU 软件编码"
            rep.stage("burn", f"烧录硬字幕（{_burn_lbl}）…")
            _burn_t0 = time.time()
            target = vid_base + ".hardburn.mp4"
            # 烧哪一份：双语 > 译文 > 原文（旧逻辑取 out_paths 第一个 .srt = 源语言）
            burn_variant = pick_burn_variant(variants)
            burn_ass = prepare_burn_ass(
                burn_variant, os.path.basename(base),
                width=frame_w, height=frame_h,
                font=opts.font, fontsize=opts.font_size)
            rep.log(f"[烧录] 字幕：{variant_label(burn_variant)}"
                    f" · 画面 {frame_w}×{frame_h}")
            ff.burn(work_src, burn_ass, target, font=opts.font)
            res.burn_encoder = getattr(ff, "last_encoder", "")
            _burn_secs = time.time() - _burn_t0
            rep.log(f"[烧录] 完成 · {encoder_label(res.burn_encoder) or '编码方式未知'}"
                    f" · 耗时 {_burn_secs:.1f}s")
            res.burned = os.path.abspath(target)
            res.outputs.append(res.burned)

        # 7) 多轨封装
        if opts.mux and is_video(src):
            rep.check_cancel()
            rep.stage("mux", "封装多轨软字幕…")
            target = vid_base + ".softsub.mkv"
            # 默认第一条「中英双语」轨（设为默认），后面跟各单语轨可切换
            tracks = build_mux_tracks(
                variants, mux_tracks, os.path.basename(base),
                src_lang_code=src_lang_code,
                detected_lang=norm_lang(opts.src_lang or res.language) or "")
            ff.mux_multi(work_src, tracks, target, default_lang=tracks[0][1])
            res.muxed = os.path.abspath(target)
            res.outputs.append(res.muxed)

        # 8) JSON（可选）
        if opts.json_out:
            import json as _json
            with open(opts.json_out, "w", encoding="utf-8") as f:
                _json.dump({
                    "input": res.input, "language": t_res.language,
                    "duration": dur, "model": opts.model, "device": t_res.device,
                    "compute_type": t_res.compute_type, "elapsed": t_res.elapsed,
                    "speed": t_res.speed,
                    "subtitles": res.subtitle_preview,
                }, f, ensure_ascii=False, indent=2)

        res.ok = True
        return res

    except Cancelled:
        res.error = "已取消"
        raise
    except Exception as e:
        res.error = f"{type(e).__name__}: {e}"
        return res
    finally:
        if tmp and os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
