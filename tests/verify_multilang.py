"""验证「多个语种字幕同时显示」：

  [1] 后端：to_ass_tracks 多 Style / 多轨堆叠 / 颜色 / 字号比例
  [2] 后端：prepare 自动发现同名字幕 + 语种标签 + render_video 多轨
  [3] 前端：工作台同时载入多轨、浮层同时显示、逐轨改样式、合成带上全部轨
  [4] 端到端：真实 FFmpeg 把多轨 ASS 烧进 MP4，抽帧确认文字确实出现

前面几项用纯断言，最后一项用 ffmpeg + Edge headless（与现有 verify_*.py 一致）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

from subgen.formats import to_ass, to_ass_tracks  # noqa: E402
from subgen import review as rv  # noqa: E402
from subgen.subio import write_subtitle, SubCue  # noqa: E402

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


# ---------------------------------------------------------------- [1] ASS 多轨
def test_ass_tracks():
    banner("[1] to_ass_tracks · 多 Style / 堆叠 / 配色 / 字号")
    tracks = [
        {"cues": [{"start": 0, "end": 2, "text": "Hello {world}"}],
         "style": {"enabled": True, "position": "bottom", "color": "#FFFFFF",
                   "font_size": 0, "bold": False}},
        {"cues": [{"start": 0, "end": 2, "text": "你好"}],
         "style": {"enabled": True, "position": "bottom", "color": "#00FF00",
                   "font_size": 0, "font_scale": 0.82, "bold": True}},
        {"cues": [{"start": 0, "end": 2, "text": "Bonjour\nle monde"}],
         "style": {"enabled": True, "position": "top", "color": "#FFA500",
                   "font_size": 30, "bold": False}},
        {"cues": [{"start": 0, "end": 2, "text": "不该出现"}],
         "style": {"enabled": False, "position": "top", "color": "#000000"}},
    ]
    ass = to_ass_tracks(tracks, width=1920, height=1080)

    styles = [l for l in ass.splitlines() if l.startswith("Style: TRK")]
    dialogs = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
    chk("启用 3 条轨 -> 3 个 Style", len(styles) == 3, str(len(styles)))
    chk("关闭的轨不产出事件", len(dialogs) == 3, str(len(dialogs)))
    chk("原文文本保留", "Hello \\{world\\}" in ass, ass[-400:])
    chk("译文文本保留", "你好" in ass)
    chk("第三轨文本保留", "Bonjour" in ass and "le monde" in ass)
    chk("关掉的轨文本不出现", "不该出现" not in ass)
    chk("多行转 \\N", r"Bonjour\Nle monde" in ass)

    # 颜色：ASS 是 BGR
    chk("译文绿色 BGR", "&H0000FF00&" in ass)
    chk("第三轨橙色 BGR", "&H0000A5FF&" in ass)
    # 字号：base = 1080*0.05 = 54；译文 0.82 倍 = 44；第三轨显式 30
    chk("译文按比例缩小到 44", any(",44," in l for l in styles), str(styles))
    chk("第三轨用显式字号 30", any(",30," in l for l in styles), str(styles))

    # 位置：bottom -> Alignment 2，top -> Alignment 8
    fields = [l.split(",") for l in styles]
    chk("底部轨对齐为 2", all(f[18] == "2" for f in fields[:2]), str([f[18] for f in fields]))
    chk("顶部轨对齐为 8", fields[2][18] == "8", fields[2][18])
    chk("默认描边色为黑", all(f[5] == "&H00000000&" for f in fields),
        str([f[5] for f in fields]))
    mv = [int(f[21]) for f in fields]  # MarginV

    # 描边颜色：解决问题「白字 + 白背景看不清」
    red = to_ass_tracks(
        [{"cues": [{"start": 0, "end": 2, "text": "X"}],
          "style": {"position": "bottom", "color": "#FFFFFF",
                    "outline_color": "#FF0000", "font_size": 40}}],
        width=1920, height=1080)
    red_fields = next(l for l in red.splitlines()
                      if l.startswith("Style: TRK")).split(",")
    chk("描边颜色可设为红色（BGR）", red_fields[5] == "&H000000FF&", red_fields[5])
    chk("底部两轨错开（原文在上、译文在下）", mv[0] > mv[1], str(mv))
    chk("顶部轨独立定位（顶对齐 + 不与原文重叠）",
        fields[2][18] == "8" and mv[2] != mv[0], str(mv))

    # 上下微调：正数上移
    def margin_of(ass_text, name="TRK"):
        line = next(l for l in ass_text.splitlines() if l.startswith("Style: " + name))
        return int(line.split(",")[21])

    def one(pos, offset):
        return to_ass_tracks(
            [{"cues": [{"start": 0, "end": 2, "text": "X"}],
              "style": {"position": pos, "offset": offset, "font_size": 40}}],
            width=1920, height=1080)

    m_bottom = margin_of(one("bottom", 0))
    m_bottom_up = margin_of(one("bottom", 50))
    m_top = margin_of(one("top", 0))
    m_top_up = margin_of(one("top", 50))
    chk("底部微调 +50 -> 上移 50px", m_bottom_up == m_bottom + 50,
        f"{m_bottom} -> {m_bottom_up}")
    chk("顶部微调 +50 -> 上移 50px", m_top_up == max(0, m_top - 50),
        f"{m_top} -> {m_top_up}")
    chk("负数微调下移", margin_of(one("bottom", -30)) == max(0, m_bottom - 30))

    # 旧接口不受影响
    from subgen.segmenter import Cue
    from subgen.formats import auto_margin_v
    legacy = to_ass([Cue(start=0, end=2, lines=["A"], trans_lines=["B"])],
                    width=1920, height=1080)
    chk("旧 to_ass 仍是单 Style", legacy.count("Style: Default") == 1)
    chk("旧 to_ass 仍是单 Event", legacy.count("Dialogue:") == 1)
    legacy_up = to_ass([Cue(start=0, end=2, lines=["A"])], width=1920, height=1080,
                       style={"position": "bottom", "offset": 40})
    chk("旧 to_ass 也支持微调",
        margin_of(legacy_up, "Default") == auto_margin_v(1080) + 40,
        str(margin_of(legacy_up, "Default")))


# ------------------------------------------------------- [1b] 主界面预览双行
def test_preview_rows():
    banner("[1b] 主界面「预览字幕」· 多语种合并成原文+译文")
    from subgen.segmenter import Cue
    from subgen.tasks import build_preview_rows

    src = [Cue(0, 2, ["Hello"]), Cue(2, 4, ["World"])]
    trans = [Cue(0, 2, ["你好"]), Cue(2, 4, ["世界"])]
    bi = [Cue(0, 2, ["Hello"], trans_lines=["你好"]),
          Cue(2, 4, ["World"], trans_lines=["世界"])]

    rows = build_preview_rows([("", src, "")], src)
    chk("单语时不虚构译文", len(rows) == 2 and not any(r["trans"] for r in rows), str(rows))

    rows = build_preview_rows([(".en", src, "en"), (".zh", trans, "zh")],
                              src, "en", "zh")
    chk("两份单语文件按时间轴配对", len(rows) == 2, str(rows))
    chk("预览同时含原文与译文",
        rows[0]["text"] == "Hello" and rows[0]["trans"] == "你好"
        and rows[1]["text"] == "World" and rows[1]["trans"] == "世界", str(rows))
    chk("时间轴取原文", rows[0]["start"] == 0 and rows[1]["end"] == 4, str(rows))

    rows = build_preview_rows(
        [(".en", src, "en"), (".zh", trans, "zh"),
         (".en-zh.bilingual", bi, "")], src, "en", "zh")
    chk("有双语版时优先用双语版", len(rows) == 2
        and rows[0]["trans"] == "你好" and rows[1]["trans"] == "世界", str(rows))

    # 语言代码对不上时（自动检测失败 / 目标码别名）也要配对，不能只剩原文
    rows = build_preview_rows([(".en", src, "en"), (".zh", trans, "zh")],
                              src, "", "")
    chk("语言码缺失时按顺序兜底配对", len(rows) == 2
        and rows[0]["text"] == "Hello" and rows[0]["trans"] == "你好", str(rows))
    rows = build_preview_rows([(".en", src, "en"), (".zh", trans, "zh")],
                              src, "zh", "zh")
    chk("源/目标被误判成同一语种时也配对", len(rows) == 2
        and rows[1]["trans"] == "世界", str(rows))
    rows = build_preview_rows([(".en", src, "en"), (".zh", trans, "zh")],
                              src, "fr", "de")
    chk("语言码完全不匹配时仍配对", len(rows) == 2
        and rows[0]["trans"] == "你好", str(rows))


# ---------------------------------------------------------------- [2] 后端桥接
def test_review_backend():
    banner("[2] review · 默认样式 / 自动发现多语种 / 标签 / 多轨合成")
    chk("默认字号 30 号", rv.DEFAULT_STYLE.get("font_size") == 30,
        str(rv.DEFAULT_STYLE.get("font_size")))
    chk("默认垂直微调为 0", rv.DEFAULT_STYLE.get("offset") == 0,
        str(rv.DEFAULT_STYLE.get("offset")))
    chk("默认描边色为黑", rv.DEFAULT_STYLE.get("outline_color") == "#000000",
        str(rv.DEFAULT_STYLE.get("outline_color")))
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    chk("浮层默认无背景填充", "background:none" in html
        and "rgba(0,0,0,.66)" not in html)
    chk("样式面板有上下微调控件", 'id="stOffset"' in html)
    chk("样式面板有描边色控件", 'id="stOutlineColor"' in html)
    chk("默认字号控件为 30", 'id="stSize" min="0" max="200" value="30"' in html)
    chk("默认微调控件为 0", 'id="stOffset" min="-3000" max="3000" step="2" value="0"' in html)

    with tempfile.TemporaryDirectory() as d:
        video = os.path.join(d, "clip.mp4")
        with open(video, "wb") as f:
            f.write(b"\x00")
        subs = {
            "clip.en.srt": "English",
            "clip.zh.srt": "中文",
            "clip.zh-en.bilingual.srt": "双语",
            "clip.ja.srt": "日本語",
        }
        for fn, txt in subs.items():
            write_subtitle(os.path.join(d, fn),
                           [SubCue(start=0, end=2, text=txt, index=1)])

        init = rv.prepare(video)
        paths = init.get("subPaths") or []
        chk("自动发现 4 份同名字幕", len(paths) == 4, str(paths))
        chk("双语版排在最前（默认就能看到两种语言）",
            "bilingual" in os.path.basename(paths[0]).lower(), str(paths[0]))
        chk("subPath 与主轨一致", init.get("subPath") == paths[0])

        api = rv.ReviewApi()
        listed = api.get_track_files()
        labels = [x["label"] for x in listed["files"]]
        chk("get_track_files 返回全部轨", len(listed["files"]) == 4)
        chk("语种标签可辨认", "中文" in labels and "English" in labels
            and "日本語" in labels and "双语" in labels, str(labels))

        one = api.load_subtitle(os.path.join(d, "clip.ja.srt"))
        chk("load_subtitle 带 label/cues", one and one["label"] == "日本語"
            and len(one["cues"]) == 1, str(one)[:200])
        chk("subtitle_label 常见后缀",
            rv.subtitle_label("x.en.srt") == "English"
            and rv.subtitle_label("x.zh.srt") == "中文"
            and rv.subtitle_label("x.zh-en.bilingual.srt") == "双语")

        # 多轨合成：替换 FFmpeg，只验证生成的 ASS 与返回结构
        import subgen.audio as audio_mod

        class FakeFF:
            def video_size(self, _p):
                return (1920, 1080)

            def burn(self, _v, _a, out, **_kw):
                with open(out, "wb") as f:
                    f.write(b"MP4")
                return out

        orig = audio_mod.FFmpeg
        audio_mod.FFmpeg = FakeFF
        try:
            style = {
                "font": "Microsoft YaHei", "font_size": 0, "outline": 2,
                "shadow": 1, "position": "bottom", "margin": 0,
                "layers": {"src": {"enabled": True, "color": "#FFFFFF"},
                           "trans": {"enabled": True, "color": "#FFFFD7"}},
                "track_styles": [],
            }
            tracks = [
                {"label": "原文", "cues": [{"start": 0, "end": 2, "text": "Hello"}],
                 "style": {"position": "bottom", "color": "#FFFFFF"}},
                {"label": "译文", "cues": [{"start": 0, "end": 2, "text": "你好"}],
                 "style": {"position": "bottom", "color": "#00FF00"}},
                {"label": "日本語", "cues": [{"start": 0, "end": 2, "text": "こんにちは"}],
                 "style": {"position": "top", "color": "#FFA500"}},
            ]
            r = api.render_video(style, [{"start": 0, "end": 2, "text": "Hello"}],
                                 tracks=tracks)
            chk("多轨合成返回 ok", r.get("ok") is True, str(r))
            chk("返回轨数 = 3", r.get("tracks") == 3, str(r.get("tracks")))
            ass = open(r["ass"], encoding="utf-8").read() if r.get("ok") else ""
            chk("ASS 含三个语种文本",
                all(x in ass for x in ("Hello", "你好", "こんにちは")), ass[-400:])
            chk("ASS 是 3 个 Style", ass.count("Style: TRK") == 3, str(ass.count("Style: TRK")))
            # 回归：前端曾把 tracks 当第 3 个位置参数传进来，被误当成 out_path。
            # 现在后端要能识别并归一化，不能再出现「合成失败」。
            r_pos = api.render_video(style, [{"start": 0, "end": 2, "text": "Hello"}], tracks)
            chk("tracks 误传为第 3 参数也能合成", r_pos.get("ok") is True, str(r_pos))
            chk("误传时仍按 3 条轨处理", r_pos.get("tracks") == 3, str(r_pos.get("tracks")))
            chk("误传时不会生成奇怪文件名",
                os.path.basename(r_pos.get("path", "")).endswith(".styled.mp4"),
                str(r_pos.get("path")))

            # 旧调用（不传 tracks）仍走单轨路径
            r2 = api.render_video(style, [{"start": 0, "end": 2, "text": "Hello\n你好"}])
            chk("不传 tracks 时兼容旧单轨", r2.get("ok") is True, str(r2))
            chk("旧路径生成单 Style", r2.get("ok")
                and "Style: Default" in open(r2["ass"], encoding="utf-8").read())
        finally:
            audio_mod.FFmpeg = orig

    import inspect
    from subgen.gui import GuiApi
    sig = inspect.signature(GuiApi.open_review)
    chk("GuiApi.open_review 支持 sub_paths", "sub_paths" in sig.parameters, str(sig))
    sig2 = inspect.signature(rv.open_review)
    chk("review.open_review 支持 sub_paths", "sub_paths" in sig2.parameters, str(sig2))


# ---------------------------------------------------------------- [3] 前端
ERROR_HOOK = """
<script>
window.__errs = [];
window.__renderCalls = [];
window.addEventListener('error', (e) => {
  window.__errs.push('ERROR: ' + (e.message||'') + ' @' + (e.lineno||0));
});
window.addEventListener('unhandledrejection', (e) => {
  window.__errs.push('PROMISE: ' + (e.reason && e.reason.message ? e.reason.message : String(e.reason)));
});
</script>
"""

CUES = {
    "bilingual": [
        {"index": 1, "start": 0, "end": 2, "text": "Hello\n你好"},
        {"index": 2, "start": 2, "end": 4, "text": "World\n世界"},
    ],
    "en": [
        {"index": 1, "start": 0, "end": 2, "text": "Hello"},
        {"index": 2, "start": 2, "end": 4, "text": "World"},
    ],
    "ja": [
        {"index": 1, "start": 0, "end": 2, "text": "こんにちは"},
        {"index": 2, "start": 2, "end": 4, "text": "世界"},
    ],
    "fr": [
        {"index": 1, "start": 0, "end": 2, "text": "Bonjour"},
        {"index": 2, "start": 2, "end": 4, "text": "Monde"},
    ],
}

MOCK = """
<script>
const CUES = __CUES__;
const STYLE_MOCK = {
  font:'Microsoft YaHei', font_size:30, color:'#FFFFFF', bold:false,
  outline:2, outline_color:'#000000', shadow:1,
  position:'bottom', offset:0, margin:0,
  layers:{src:{enabled:true,font_size:0,color:'#FFFFFF',bold:false},
          trans:{enabled:true,font_size:0,color:'#FFFFD7',bold:false}},
  track_styles:[{key:'clip.en.srt', enabled:true, position:'top',
                 color:'#FF00FF', font_size:0, bold:false}]
};
const info = (p) => {
  const n = String(p||'').replace(/\\\\/g,'/').split('/').pop().toLowerCase();
  if (n.includes('bilingual')) return ['双语', CUES.bilingual];
  if (n.includes('.en.')) return ['English', CUES.en];
  if (n.includes('.ja.')) return ['日本語', CUES.ja];
  return ['Français', CUES.fr];
};
window.pywebview = { api: {
  review_init: async () => ({
    videoPath:'C:\\\\fake\\\\clip.mp4', videoUrl:'', mediaType:'video',
    subPath:'C:\\\\fake\\\\clip.zh-en.bilingual.srt',
    subPaths:['C:\\\\fake\\\\clip.zh-en.bilingual.srt',
              'C:\\\\fake\\\\clip.en.srt',
              'C:\\\\fake\\\\clip.ja.srt']
  }),
  load_subtitle: async (p) => { const [label,cues]=info(p);
    return {path:p, label, cues:JSON.parse(JSON.stringify(cues))}; },
  get_track_files: async () => ({ok:true, files:[
    {path:'C:\\\\fake\\\\clip.zh-en.bilingual.srt',label:'双语'},
    {path:'C:\\\\fake\\\\clip.en.srt',label:'English'},
    {path:'C:\\\\fake\\\\clip.ja.srt',label:'日本語'}]}),
  get_style: async () => ({ok:true, style:JSON.parse(JSON.stringify(STYLE_MOCK))}),
  save_style: async () => ({ok:true}),
  save_subtitle: async () => ({ok:true}),
  get_waveform: async () => ({ok:false}),
  pick_subtitle: async () => null,
  pick_subtitles: async () => ([{path:'C:\\\\fake\\\\clip.fr.srt',
     label:'Français', cues:JSON.parse(JSON.stringify(CUES.fr))}]),
  render_video: async (s, cues, out_path, tracks) => {
    window.__renderCalls.push({style:s, cues, out_path, tracks});
    return {ok:true, path:'C:\\\\fake\\\\clip.styled.mp4', tracks:(tracks||[]).length,
            encoder:'nvenc'};
  },
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = """
<script>
setTimeout(async () => {
  const R = {};
  try {
    await new Promise(r => setTimeout(r, 1100));
    R.tracks = S.tracks.length;
    R.labels = S.tracks.map(t => t.label);
    R.groups = document.querySelectorAll('#subOverlay .ov-group').length;
    R.extraGroups = document.querySelectorAll('#subOverlay .ov-group[data-extra]').length;

    // 模拟「正在播放」，让浮层真的渲染出多语种
    media = {paused:false, currentTime:0.5, videoHeight:1080, clientHeight:540,
             duration:4, play:()=>{}, pause:()=>{}};
    S.cur = 0;
    syncOverlay();
    R.primarySrc = document.getElementById('subOverlaySrc').textContent;
    R.primaryTrans = document.getElementById('subOverlayTrans').textContent;
    R.extraTexts = Array.from(document.querySelectorAll('#subOverlay .ov-group[data-extra]'))
                        .map(g => g.firstElementChild.textContent);
    R.visibleGroups = Array.from(document.querySelectorAll('#subOverlay .ov-group'))
                           .filter(g => !g.classList.contains('hide')).length;
    // 暂停时（例如点选某句校对）也必须能看到全部语种
    media.paused = true; syncOverlay();
    R.visiblePaused = Array.from(document.querySelectorAll('#subOverlay .ov-group'))
                           .filter(g => !g.classList.contains('hide')).length;
    media.paused = false; syncOverlay();
    R.savedPos = S.tracks[1].position;
    R.savedColor = S.tracks[1].color;
    R.topPos = document.querySelector('#subOverlay .ov-group[data-track="'+S.tracks[1].id+'"]').style.top;
    R.bottomPos = document.querySelector('#subOverlay .ov-group[data-track="'+S.tracks[2].id+'"]').style.bottom;

    // 逐轨改位置（走真实 UI 事件绑定）
    const rows = document.querySelectorAll('#trackList .tb-row');
    R.rows = rows.length;
    const sel = rows[2].querySelector('.tb-pos');
    sel.value = 'top'; sel.dispatchEvent(new Event('input', {bubbles:true}));
    R.changedPos = S.tracks[2].position;
    R.changedGroupTop = document.querySelector('#subOverlay .ov-group[data-track="'+S.tracks[2].id+'"]').style.top;

    // 逐轨改颜色
    const color = rows[2].querySelector('.tb-color');
    color.value = '#00FF00'; color.dispatchEvent(new Event('input', {bubbles:true}));
    R.changedColor = S.tracks[2].color.toLowerCase();
    R.changedElColor = document.querySelector('#subOverlay .ov-group[data-track="'+S.tracks[2].id+'"] > div').style.color;

    // 上下微调：默认 0，改成 60（画面缩放 0.5 -> 实际上移 30px）
    R.defaultOffset = document.getElementById('stOffset').value;
    const beforeBottom = parseFloat(document.getElementById('ovPrimary').style.bottom) || 0;
    const offEl = document.getElementById('stOffset');
    offEl.value = '60'; offEl.dispatchEvent(new Event('input', {bubbles:true}));
    R.offsetCollected = S.style.offset;
    R.offsetDelta = (parseFloat(document.getElementById('ovPrimary').style.bottom) || 0) - beforeBottom;
    R.overlayBg = getComputedStyle(document.querySelector('.ov-group[data-extra] > div')).backgroundColor;

    // 描边颜色：白字压白背景时改深色
    const ocEl = document.getElementById('stOutlineColor');
    ocEl.value = '#FF0000'; ocEl.dispatchEvent(new Event('input', {bubbles:true}));
    R.outlineCollected = S.style.outline_color.toLowerCase();
    R.outlineShadow = document.getElementById('subOverlaySrc').style.textShadow;

    // 追加一条字幕轨
    document.getElementById('btnAddTrack').click();
    await new Promise(r => setTimeout(r, 180));
    R.afterAdd = S.tracks.length;
    R.styleSavedTracks = collectStyle().track_styles.length;

    // 合成：应把主轨原文/译文 + 所有附加轨一起交给后端
    document.getElementById('stRender').click();
    await new Promise(r => setTimeout(r, 220));
    const call = window.__renderCalls[0] || {};
    R.renderOutPath = call.out_path;
    R.renderTracks = (call.tracks || []).length;
    R.renderLabels = (call.tracks || []).map(t => t.label);
    R.renderTexts = (call.tracks || []).map(t => (t.cues||[]).map(c => c.text).join('/')).join('|');
    R.renderHint = document.getElementById('stHint').textContent;

    // 切换编辑轨：右侧逐句列表跟到目标轨，浮层/合成仍用主轨
    const editBtns = document.querySelectorAll('#trackList .tb-edit');
    R.editBtns = editBtns.length;
    if (editBtns.length){
      editBtns[editBtns.length - 1].click();
      R.editId = S.editTrackId;
      R.editCue = S.cues[0] ? S.cues[0].text : '';
      R.primaryCue = primaryCues()[0] ? primaryCues()[0].text : '';
      R.activePath = activeTrack().path;
      R.editChip = document.getElementById('editTrackName').textContent;
      // 切轨后主轨浮层仍按自己的时间轴显示，不该因为编辑轨 cur 复位而消失
      media.currentTime = 0.5; syncOverlay();
      R.primaryVisibleAfterSwitch =
        !document.getElementById('ovPrimary').classList.contains('hide');
      R.primarySrcAfterSwitch = document.getElementById('subOverlaySrc').textContent;
    }
    // 未保存状态按轨隔离；撤销跨轨时自动切回快照所属的轨
    setEditTrack('primary'); S.cur = 0;   // 走正式切换，DOM 才会重绘
    tlPushHist();
    S.cues[0].text = 'CHANGED'; S.dirty = true; updateStat();
    R.dirtyBefore = document.getElementById('stat').textContent.indexOf('未保存') >= 0;
    const eb = document.querySelectorAll('#trackList .tb-edit');
    if (eb.length) eb[0].click();
    R.dirtyAfter = document.getElementById('stat').textContent.indexOf('未保存') >= 0;
    tlUndo();
    R.undoTrack = S.editTrackId;
    R.undoText = primaryCues()[0] ? primaryCues()[0].text : '';
    R.errors = window.__errs || [];
  } catch(e) {
    R.fatal = e.message + ' | ' + (e.stack||'').split('\\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
}, 1800);
</script>
"""


def test_frontend():
    banner("[3] 工作台前端 · 多轨叠加 / 逐轨样式 / 合成传参")
    if not os.path.isfile(EDGE):
        print("  SKIP  Edge 不存在，跳过前端验证")
        return
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_multilang_test.html")
    mock = MOCK.replace("__CUES__", json.dumps(CUES, ensure_ascii=False))
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", ERROR_HOOK + "</head>")
                    .replace("</body>", mock + CHECKS + "</body>"))

    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--virtual-time-budget=9000",
         "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        chk("前端返回测试结果", False, (r.stdout or "")[:400])
        return
    d = json.loads(m.group(1))
    errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]

    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))
    chk("自动载入 3 条字幕轨", d.get("tracks") == 3, str(d.get("tracks")))
    chk("语种标签齐全",
        set(d.get("labels") or []) == {"双语", "English", "日本語"}, str(d.get("labels")))
    chk("浮层有 3 个分组（主轨 + 2 附加轨）", d.get("groups") == 3, str(d.get("groups")))
    chk("附加轨分组数 = 2", d.get("extraGroups") == 2, str(d.get("extraGroups")))

    chk("主轨显示原文", d.get("primarySrc") == "Hello", str(d.get("primarySrc")))
    chk("主轨显示译文", d.get("primaryTrans") == "你好", str(d.get("primaryTrans")))
    chk("两条附加轨同时显示各自语种",
        set(d.get("extraTexts") or []) == {"Hello", "こんにちは"}, str(d.get("extraTexts")))
    chk("播放时 3 组字幕同时可见", d.get("visibleGroups") == 3, str(d.get("visibleGroups")))
    chk("暂停定位时 3 组字幕仍同时可见", d.get("visiblePaused") == 3, str(d.get("visiblePaused")))

    chk("恢复上次的逐轨位置", d.get("savedPos") == "top", str(d.get("savedPos")))
    chk("恢复上次的逐轨颜色", (d.get("savedColor") or "").lower() == "#ff00ff",
        str(d.get("savedColor")))
    chk("顶部轨用 top 定位", bool(d.get("topPos")), str(d.get("topPos")))
    chk("底部轨用 bottom 定位", bool(d.get("bottomPos")), str(d.get("bottomPos")))

    chk("轨道面板列出 3 行", d.get("rows") == 3, str(d.get("rows")))
    chk("逐轨改位置生效", d.get("changedPos") == "top", str(d.get("changedPos")))
    chk("改位置后浮层重新定位", bool(d.get("changedGroupTop")), str(d.get("changedGroupTop")))
    chk("逐轨改颜色生效", (d.get("changedColor") or "").lower() == "#00ff00",
        str(d.get("changedColor")))
    chk("改颜色后浮层跟着变", "0, 255, 0" in (d.get("changedElColor") or "")
        or (d.get("changedElColor") or "").lower() == "#00ff00", str(d.get("changedElColor")))
    chk("微调默认 0", d.get("defaultOffset") == "0", str(d.get("defaultOffset")))
    chk("上下微调值可收集", d.get("offsetCollected") == 60, str(d.get("offsetCollected")))
    chk("微调让浮层上移 30px", abs((d.get("offsetDelta") or 0) - 30) <= 2,
        str(d.get("offsetDelta")))
    chk("浮层默认无背景填充", "rgba(0, 0, 0, 0)" in (d.get("overlayBg") or ""),
        str(d.get("overlayBg")))
    chk("描边颜色可收集", (d.get("outlineCollected") or "") == "#ff0000",
        str(d.get("outlineCollected")))
    chk("描边颜色应用到浮层",
        "255, 0, 0" in (d.get("outlineShadow") or "")
        or "#ff0000" in (d.get("outlineShadow") or "").lower(),
        str(d.get("outlineShadow")))

    chk("追加字幕轨成功", d.get("afterAdd") == 4, str(d.get("afterAdd")))
    chk("样式包含 3 条附加轨配置", d.get("styleSavedTracks") == 3,
        str(d.get("styleSavedTracks")))
    # 主轨双语 -> 原文 + 译文两条，再加 3 条附加轨 = 5
    chk("合成调用第 3 参数是空输出路径", d.get("renderOutPath") == "",
        str(d.get("renderOutPath")))
    chk("合成带上全部轨（5 条）", d.get("renderTracks") == 5, str(d.get("renderTracks")))
    chk("合成含各语种文本",
        all(x in (d.get("renderTexts") or "") for x in ("Hello", "你好", "こんにちは", "Bonjour")),
        str(d.get("renderTexts")))
    chk("提示显示已合成轨数", "5 条字幕轨" in (d.get("renderHint") or ""),
        str(d.get("renderHint")))
    chk("提示显示 GPU 加速", "GPU" in (d.get("renderHint") or ""),
        str(d.get("renderHint")))

    chk("每条附加轨都有「编辑」入口", d.get("editBtns") == 3, str(d.get("editBtns")))
    chk("点编辑切到目标轨", d.get("editId") not in (None, "", "primary"), str(d.get("editId")))
    chk("右侧逐句列表显示目标轨内容", d.get("editCue") == "Bonjour", str(d.get("editCue")))
    chk("浮层/合成仍锁定主轨（双语主轨原文）",
        str(d.get("primaryCue") or "").startswith("Hello"), str(d.get("primaryCue")))
    chk("保存路径指向正在编辑的轨", "fr.srt" in str(d.get("activePath") or ""),
        str(d.get("activePath")))
    chk("头部标注当前编辑轨", bool(d.get("editChip")), str(d.get("editChip")))
    chk("切轨后主轨浮层仍可见", d.get("primaryVisibleAfterSwitch") is True,
        str(d.get("primaryVisibleAfterSwitch")))
    chk("切轨后浮层显示主轨原文",
        str(d.get("primarySrcAfterSwitch") or "").startswith("Hello"),
        str(d.get("primarySrcAfterSwitch")))
    chk("本轨修改显示未保存", d.get("dirtyBefore") is True, str(d.get("dirtyBefore")))
    chk("切到别的轨不串未保存状态", d.get("dirtyAfter") is False, str(d.get("dirtyAfter")))
    chk("撤销跨轨自动切回主轨", d.get("undoTrack") == "primary", str(d.get("undoTrack")))
    chk("撤销恢复主轨原文",
        str(d.get("undoText") or "").startswith("Hello"), str(d.get("undoText")))


# ---------------------------------------------------------------- [4] 真实烧录
def test_real_burn():
    banner("[4] 真实 FFmpeg · 多轨 ASS 烧进 MP4")
    from subgen.audio import FFmpeg
    ff = FFmpeg()
    if not os.path.isfile(ff.ffmpeg):
        print("  SKIP  ffmpeg 不存在，跳过真实烧录")
        return
    with tempfile.TemporaryDirectory() as d:
        video = os.path.join(d, "src.mp4")
        ass = os.path.join(d, "multi.ass")
        out = os.path.join(d, "out.mp4")
        gen = subprocess.run(
            [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=2",
             "-pix_fmt", "yuv420p", video],
            capture_output=True, text=True, timeout=120,
        )
        chk("生成测试视频", gen.returncode == 0, (gen.stderr or "")[-300:])

        tracks = [
            {"cues": [{"start": 0, "end": 2, "text": "HELLO"}],
             "style": {"position": "bottom", "color": "#FFFFFF", "font_size": 36}},
            {"cues": [{"start": 0, "end": 2, "text": "NIHAO"}],
             "style": {"position": "bottom", "color": "#00FF00", "font_size": 30}},
            {"cues": [{"start": 0, "end": 2, "text": "KONNICHIWA"}],
             "style": {"position": "top", "color": "#FFA500", "font_size": 30}},
        ]
        with open(ass, "w", encoding="utf-8") as f:
            f.write(to_ass_tracks(tracks, width=640, height=360))
        try:
            ff.burn(video, ass, out)
            chk("libass 接受多 Style ASS", os.path.isfile(out) and os.path.getsize(out) > 1000,
                str(os.path.getsize(out) if os.path.isfile(out) else 0))
            chk("报告实际编码器（GPU 优先省内存）", ff.last_encoder in ("nvenc", "x264"),
                str(ff.last_encoder))
            out2 = os.path.join(d, "out_x264.mp4")
            ff.burn(video, ass, out2, encoder="x264")
            chk("强制 CPU x264 也可用", os.path.isfile(out2) and os.path.getsize(out2) > 1000,
                str(os.path.getsize(out2) if os.path.isfile(out2) else 0))
        except Exception as e:
            chk("libass 接受多 Style ASS", False, f"{type(e).__name__}: {e}")
            return

        # 抽一帧原始 RGB：纯色背景只有 1 种颜色，烧上文字后必然出现大量新颜色
        raw = subprocess.run(
            [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", "1",
             "-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, timeout=120,
        )
        buf = raw.stdout
        colors = {tuple(buf[i:i + 3]) for i in range(0, len(buf) - 3, 3)}
        chk("画面里确实出现了字幕文字（多色像素）", len(colors) > 30, str(len(colors)))
        chk("白色原文出现", any(all(c > 200 for c in p) for p in colors))
        chk("绿色译文出现", any(p[1] > 170 and p[0] < 130 and p[2] < 130 for p in colors))
        chk("橙色第三轨出现", any(p[0] > 190 and 90 < p[1] < 210 and p[2] < 120 for p in colors))


def test_highres_font_scaling():
    banner("[5] 高分辨率字号归一化（4320x7680 竖屏等）")
    from subgen.formats import auto_margin_v, AUTO_MARGIN_V_RATIO

    def style_of(w, h, fontsize=50, outline=10, offset=1000):
        tracks = [{
            "cues": [{"start": 0, "end": 2, "text": "Hi"}],
            "style": {"position": "bottom", "font_size": 0,
                      "outline": outline, "offset": offset},
        }]
        ass = to_ass_tracks(tracks, width=w, height=h,
                            fontsize=fontsize, outline=outline)
        line = next(l for l in ass.splitlines() if l.startswith("Style: TRK"))
        f = line.split(",")
        return {"size": int(f[2]), "outline": int(f[16]), "mv": int(f[21])}

    hd = style_of(1920, 1080)
    tall = style_of(4320, 7680)
    small = style_of(640, 360)

    chk("1080p 字号保持界面原值", hd["size"] == 50, str(hd))
    chk("4320x7680 字号放大约 7.1 倍", tall["size"] == 356, str(tall))
    chk("高分辨率描边同步放大", tall["outline"] == 71, str(tall))
    chk("低分辨率不缩小（避免新的看不见）", small["size"] == 50, str(small))
    # 微调 offset 是视频原始像素，不应被字号归一化重复放大
    chk("微调 offset 保持原始像素",
        tall["mv"] == auto_margin_v(7680) + 1000, str(tall["mv"]))

    # 自动底部边距 = 画面高度 17%（避开播放器进度条/控制栏遮挡）
    chk("自动边距比例是 17%", AUTO_MARGIN_V_RATIO == 0.17)
    chk("1080p 自动边距 = 184（旧 54）", auto_margin_v(1080) == 184,
        str(auto_margin_v(1080)))
    chk("720×1280 竖屏自动边距 = 218（旧 64）", auto_margin_v(1280) == 218,
        str(auto_margin_v(1280)))
    chk("小画面边距有下限 24", auto_margin_v(100) == 24, str(auto_margin_v(100)))

    # 预览浮层必须用同一基准，否则「预览对、成片不对」
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    chk("浮层用 fontRef=min(1080,vh) 同一基准", "fontRef = Math.min(1080, vh)" in html)
    chk("浮层描边同步基准", "* shownH / fontRef" in html)
    chk("浮层自动边距同为 17%（与后端一致）", "fontRef * 0.17" in html)


def main() -> int:
    test_ass_tracks()
    test_preview_rows()
    test_review_backend()
    test_frontend()
    test_real_burn()
    test_highres_font_scaling()
    print("\n" + "=" * 64)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
